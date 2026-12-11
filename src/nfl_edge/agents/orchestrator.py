"""One daily pass: refresh inputs, gate, run lines and DFS, debate the flags, publish the card.

`run` takes its I/O as arguments so tests never open a database. The CLI wires the
real phase runner and the real tables.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from .card import annotate_bet, build_items, diff_flips, ids_to_supersede
from .contracts import AgentResponse, StaleFlag
from .freshness import Kickoff, Snapshot, check_freshness

Runner = Callable[[list[str]], str]


@dataclass
class RunReport:
    run_id: str
    status: str
    flags: list[StaleFlag] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    revalidated: bool = False
    phases: list[str] = field(default_factory=list)
    csv_path: str | None = None

    @property
    def n_published(self) -> int:
        return sum(1 for i in self.items if i["status"] == "published")

    @property
    def n_withheld(self) -> int:
        return sum(1 for i in self.items if i["status"] == "withheld")

    @property
    def n_human(self) -> int:
        return sum(1 for i in self.items if i["status"] == "needs_human")


def _research(runner: Runner, season: int, week: int) -> None:
    sw = ["--season", str(season), "--week", str(week)]
    runner(["ingest", "odds-api", "--markets", "h2h,spreads,totals", "--regions", "us"])
    runner(["ingest", "fantasypros-status", *sw])


def execute(
    season: int,
    week: int,
    *,
    now: datetime,
    snapshots: list[Snapshot],
    kickoffs: list[Kickoff],
    runner: Runner,
    bets: list[dict] | None = None,
    lineups: list[dict] | None = None,
    slate_rows: list[dict] | None = None,
    previous_items: list[dict] | None = None,
    debates: dict[str, dict] | None = None,
    veto_ids: set[str] | None = None,
    run_phases: Callable[[str], str] | None = None,
    sim_run_id: str | None = None,
    reload_inputs: Callable[[], tuple[list[Snapshot], list[Kickoff]]] | None = None,
    after_phases: Callable[[], dict] | None = None,
) -> RunReport:
    """The daily flow. Revalidates stale inputs once, then withholds if they stay stale."""
    orch = str(uuid4())
    report = RunReport(run_id=orch, status="ok")
    _research(runner, season, week)

    def current() -> tuple[list[Snapshot], list[Kickoff]]:
        if reload_inputs is None:
            return snapshots, kickoffs
        return reload_inputs()

    snapshots, kickoffs = current()
    first = check_freshness(snapshots, kickoffs, now)
    if first:
        report.revalidated = True
        _research(runner, season, week)
        snapshots, kickoffs = current()
        still = check_freshness(snapshots, kickoffs, now, action="blocked")
        if still:
            report.flags = still
            report.status = "stale_inputs"
            report.items = build_items(
                bets=bets or [],
                lineups=lineups or [],
                slate_rows=slate_rows or [],
                stale=True,
                stale_reason="stale inputs after revalidation",
                run_id=sim_run_id,
            )
            report.events = _events(previous_items or [], report.items, season, week)
            return report
        report.flags = [
            StaleFlag(dataset_id=f.dataset_id, kind=f.kind, age_min=f.age_min,
                      threshold_min=f.threshold_min, action="revalidated")
            for f in first
        ]

    phase_runner = run_phases or (lambda name: runner([name, "--season", str(season), "--week", str(week)]))
    for phase in ("lines", "dfs"):
        phase_runner(phase)
        report.phases.append(phase)

    if after_phases is not None:
        refreshed = after_phases()
        bets = refreshed.get("bets", bets)
        lineups = refreshed.get("lineups", lineups)
        slate_rows = refreshed.get("slate_rows", slate_rows)
        if "debates" in refreshed:
            debates = refreshed["debates"]
        if "veto_ids" in refreshed:
            veto_ids = refreshed["veto_ids"]

    report.items = build_items(
        bets=bets or [],
        lineups=lineups or [],
        slate_rows=slate_rows or [],
        debate_by_ref=debates,
        veto_ids=veto_ids,
        run_id=sim_run_id,
    )
    report.events = _events(previous_items or [], report.items, season, week)
    if any(i["status"] == "needs_human" for i in report.items):
        report.status = "partial"
    return report


def _events(previous: list[dict], current: list[dict], season: int, week: int) -> list[dict]:
    flips = diff_flips(previous, current)
    for flip in flips:
        flip["season"] = season
        flip["week"] = week
        flip["reason"] = _reason(flip)
    return flips


def _reason(flip: dict) -> str:
    after = flip.get("after") or {}
    reason = after.get("reason")
    if reason:
        return str(reason)
    if flip.get("before") and flip.get("after") is None:
        return "published pick left the card"
    if flip.get("before") is None:
        return "new published item"
    return "published payload changed"


def response_from(report: RunReport, request_id: str, generated_at: datetime) -> AgentResponse:
    return AgentResponse(
        request_id=request_id,
        from_agent="orchestrator",
        status=report.status if report.status in ("ok", "partial", "stale_inputs", "error") else "error",
        outputs_written=[i["ref_key"] for i in report.items if i["status"] == "published"],
        stale_flags=report.flags,
        confidence=1.0 if report.status == "ok" else 0.0,
        generated_at=generated_at,
    )


def gap_debates(run_id: str) -> dict[str, dict]:
    """Spread or total gaps vs the market wait for a person. No model call, no guess."""
    from ..db import read_sql

    df = read_sql(
        """
        select game_id, check_name, detail
        from model.sim_checks
        where run_id = %s and passed = false
          and check_name in ('spread_gap_vs_market', 'total_gap_vs_market')
        """,
        (run_id,),
    )
    out: dict[str, dict] = {}
    if df.is_empty():
        return out
    for row in df.iter_rows(named=True):
        gid = row["game_id"]
        detail = row["detail"] or row["check_name"]
        prev = out.get(gid)
        reason = detail if prev is None else f"{prev['reason']}; {detail}"
        out[gid] = {
            "status": "needs_human",
            "reason": f"{reason}. A person decides.",
            "debate_id": None if prev is None else prev["debate_id"],
        }
        if out[gid]["debate_id"] is None:
            out[gid]["debate_id"] = str(uuid4())
    return out


def load_and_run(season: int, week: int) -> RunReport:
    """CLI entry. Reads freshness, the newest sim's edges, and DFS lineups, then publishes."""
    from datetime import UTC

    from .. import workflow
    from ..db import read_sql
    from ..rebuild import newest_run

    now = datetime.now(UTC)

    def reload() -> tuple[list[Snapshot], list[Kickoff]]:
        stamps = read_sql("select kind, fetched_at from ops.data_freshness")
        if stamps.is_empty():
            raise RuntimeError("ops.data_freshness returned no rows; migrate 0054 is not applied")
        snaps = [
            Snapshot(kind=r["kind"], fetched_at=r["fetched_at"], dataset_id=r["kind"])
            for r in stamps.iter_rows(named=True)
        ]
        games = read_sql(
            """
            select game_id,
                   (gameday::timestamp + coalesce(nullif(btrim(gametime), '')::time, time '23:59'))
                     at time zone 'America/New_York' as kickoff
            from raw.schedules
            where season = %s and week = %s and coalesce(game_type, '') <> 'PRE'
            """,
            (season, week),
        )
        kicks = [
            Kickoff(game_id=r["game_id"], at=r["kickoff"])
            for r in ([] if games.is_empty() else games.iter_rows(named=True))
        ]
        return snaps, kicks

    snapshots, kickoffs = reload()
    newest = newest_run(season, week)
    sim_run = None if newest is None else newest[0]
    bets = _bets(sim_run) if sim_run else []
    lineups, slate_rows = _lineups(season, week, sim_run) if sim_run else ([], [])
    previous = _previous_card(season, week)

    def phases(name: str) -> str:
        slate = "main" if name == "dfs" else None
        return workflow.run_phase(name, workflow.Context(season, week, slate=slate))

    def after() -> dict:
        fresh_run = newest_run(season, week)
        rid = None if fresh_run is None else fresh_run[0]
        fresh_bets = _bets(rid) if rid else []
        fresh_lineups, fresh_slate = _lineups(season, week, rid) if rid else ([], [])
        return {
            "bets": fresh_bets,
            "lineups": fresh_lineups,
            "slate_rows": fresh_slate,
            "debates": gap_debates(rid) if rid else {},
            "veto_ids": set(),
        }

    report = execute(
        season, week, now=now, snapshots=snapshots, kickoffs=kickoffs,
        runner=workflow.run_cli, bets=bets, lineups=lineups, slate_rows=slate_rows,
        previous_items=previous, run_phases=phases, sim_run_id=sim_run,
        reload_inputs=reload, after_phases=after,
    )
    _persist(report, season, week)
    report.csv_path = _write_card_csv(report, season, week)
    return report


def _write_card_csv(report: RunReport, season: int, week: int) -> str | None:
    """DK upload for the published cut. Nothing is written when every lineup was withheld."""
    from pathlib import Path

    from ..dfs.parse import upload_filename
    from ..rebuild import newest_run
    from .card import write_upload_csv

    if not any(i["kind"] == "lineup" and i["status"] == "published" for i in report.items):
        return None
    newest = newest_run(season, week)
    rid = None if newest is None else newest[0]
    _, slate_rows = _lineups(season, week, rid) if rid else ([], [])
    slate_id = f"{season}_{week:02d}_main"
    path = Path("data") / "dfs" / report.run_id / "dk" / "main" / upload_filename(slate_id, report.run_id, "card")
    write_upload_csv(path, report.items, slate_rows)
    return str(path)


def _persist(report: RunReport, season: int, week: int) -> None:
    from ..db import read_sql
    from .workspace import insert_card_row, log_event, supersede_card

    live = read_sql(
        """
        select id::text as id, ref_key from ops.agent_card
        where season = %s and week = %s and status <> 'superseded'
        """,
        (season, week),
    )
    rows = [] if live.is_empty() else list(live.iter_rows(named=True))
    by_ref = {r["ref_key"]: r["id"] for r in rows}
    for old_id in ids_to_supersede(rows, report.items):
        supersede_card(old_id)
    for item in report.items:
        old = by_ref.get(item["ref_key"])
        if old:
            supersede_card(old)
            item["supersedes_id"] = old
        item["season"] = season
        item["week"] = week
        item["orchestration_run_id"] = report.run_id
        insert_card_row(item)
    for event in report.events:
        log_event(
            actor="orchestrator",
            type="conclusion_flipped",
            reason=event["reason"],
            before=event.get("before"),
            after=event.get("after"),
            run_id=report.run_id,
            season=season,
            week=week,
            game_id=event.get("game_id"),
            dataset_refs=[],
        )


def _bets(run_id: str) -> list[dict]:
    from ..db import read_sql

    df = read_sql(
        """
        select e.ref_id as game_id, e.market_type, e.side, e.edge::float8 as edge,
               e.kelly_fraction::float8 as kelly_fraction, e.price,
               m.spread_line, m.total_line, s.home_team, s.away_team, s.gameday,
               case
                 when s.game_id is null or s.gameday is null then true
                 else (
                   (s.gameday::timestamp
                     + coalesce(nullif(btrim(s.gametime), '')::time, time '23:59'))
                     at time zone 'America/New_York'
                 ) <= now()
               end as started,
               not exists (
                 select 1 from model.sim_checks c
                 where c.run_id = e.run_id and c.game_id = e.ref_id
                   and c.passed = false and c.severity = 'invariant'
               ) as checks_ok,
               (
                 select string_agg(distinct c.check_name, '; ')
                 from model.sim_checks c
                 where c.run_id = e.run_id and c.game_id = e.ref_id
                   and c.passed = false and c.severity = 'invariant'
               ) as check_reason
        from model.edges e
        join model.edges_latest l
          on l.run_id = e.run_id and l.market_line_id = e.market_line_id
         and l.market_type = e.market_type and l.side = e.side
        join model.market_lines_latest m on m.id = e.market_line_id
        left join raw.schedules s on s.game_id = e.ref_id
        where e.run_id = %s and e.edge >= 0.03
        """,
        (run_id,),
    )
    if df.is_empty():
        return []
    return [annotate_bet(row) for row in df.iter_rows(named=True)]


def _lineups(season: int, week: int, run_id: str) -> tuple[list[dict], list[dict]]:
    from ..db import read_sql

    slate = f"{season}_{week:02d}_main"
    salaries = read_sql(
        """
        select player_dk_id::text as player_dk_id, name, position, roster_position,
               team, salary, game_info, player_id
        from raw.dk_salaries
        where site = 'dk' and slate_id = %s
        """,
        (slate,),
    )
    rows = [] if salaries.is_empty() else list(salaries.iter_rows(named=True))
    built = read_sql(
        """
        select lineup_id::text as lineup_id, lineup, salary_used, proj_fpts::float8 as proj_fpts
        from model.dfs_lineups
        where run_id = %s and slate_id = %s
        order by lineup_id
        """,
        (run_id, slate),
    )
    lineups = []
    if not built.is_empty():
        for raw in built.iter_rows(named=True):
            body = raw["lineup"] or {}
            if isinstance(body, str):
                import json
                body = json.loads(body)
            players = body.get("players") or []
            lineups.append({
                "lineup_id": raw["lineup_id"],
                "dk_ids": [str(p.get("dk_id")) for p in players if p.get("dk_id")],
                "slots": [p.get("slot") for p in players],
                "names": [p.get("name") for p in players],
                "salary_used": raw["salary_used"],
                "proj_fpts": raw["proj_fpts"],
                "slate": "main",
            })
    return lineups, rows


def _previous_card(season: int, week: int) -> list[dict]:
    from ..db import read_sql

    df = read_sql(
        """
        select ref_key, kind, status, payload, game_id, reason
        from ops.agent_card
        where season = %s and week = %s and status <> 'superseded'
        """,
        (season, week),
    )
    if df.is_empty():
        return []
    return list(df.iter_rows(named=True))


def revalidate(season: int, week: int) -> list[StaleFlag]:
    """Pull odds and injury status once, then report what is still stale."""
    from datetime import UTC

    from .. import workflow

    _research(workflow.run_cli, season, week)
    return enforce_safe(season, week, datetime.now(UTC))


def enforce_safe(season: int, week: int, now: datetime) -> list[StaleFlag]:
    from .freshness import enforce
    return enforce(season, week, now)


def apply_decision(card_id: str, decision: str) -> str:
    """Operator keep/drop on a needs_human row. Inserts a new version; payload is copied."""
    from ..db import read_sql
    from .workspace import insert_card_row, log_event, supersede_card

    if decision not in ("keep", "drop"):
        raise ValueError("decision must be keep or drop")
    df = read_sql(
        """
        select id::text as id, season, week, kind, status, run_id::text as run_id,
               orchestration_run_id::text as orchestration_run_id, slate, game_id,
               ref_key, payload, basis, confidence, reason
        from ops.agent_card where id = %s::uuid
        """,
        (card_id,),
    )
    if df.is_empty():
        raise RuntimeError(f"no card row {card_id}")
    row = df.row(0, named=True)
    if row["status"] != "needs_human":
        raise RuntimeError(f"card row is {row['status']}, not needs_human")
    supersede_card(card_id)
    new_status = "published" if decision == "keep" else "withheld"
    written = insert_card_row({
        **row,
        "status": new_status,
        "supersedes_id": card_id,
        "reason": f"operator {decision}",
        "owner_agent": "orchestrator",
    })
    log_event(
        actor="operator",
        type="human_decision",
        reason=f"operator {decision}",
        before={"status": "needs_human", "id": card_id},
        after={"status": new_status, "id": written},
        season=row["season"],
        week=row["week"],
        game_id=row["game_id"],
        run_id=row["orchestration_run_id"],
    )
    return written
