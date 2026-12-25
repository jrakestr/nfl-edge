"""One daily pass: refresh inputs, gate, run lines and DFS, debate the flags, publish the card.

`run` takes its I/O as arguments so tests never open a database. The CLI wires the
real phase runner and the real tables.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import uuid4

from .card import annotate_bet, build_items, diff_flips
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
    resolutions: list = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)

    @property
    def n_published(self) -> int:
        return sum(1 for i in self.items if i["status"] == "published")

    @property
    def n_withheld(self) -> int:
        return sum(1 for i in self.items if i["status"] == "withheld")

    @property
    def n_human(self) -> int:
        return sum(1 for i in self.items if i["status"] == "needs_human")


def _research(
    runner: Runner,
    season: int,
    week: int,
    retry: list[StaleFlag] | None = None,
    *,
    force_odds: bool = False,
) -> None:
    from ..workflow import StepFailed

    sw = ["--season", str(season), "--week", str(week)]
    pulls = {
        "depth_chart": ["ingest", "depth-charts", "--season", str(season)],
        "injuries": ["ingest", "fantasypros-status", *sw],
        "odds": ["ingest", "odds-api", "--markets", "h2h,spreads,totals", "--regions", "us",
                 *(["--force"] if (retry is not None or force_odds) else [])],
    }
    for kind, args in pulls.items():
        if retry is not None and kind not in {f.kind for f in retry}:
            continue
        try:
            runner(args)
        except StepFailed:
            # A duplicate pull is a soft error. Only persisted timestamps clear the gate.
            print(f"{kind} refresh failed; checking stored timestamp")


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
    clock: Callable[[], datetime] | None = None,
    orchestration_id: str | None = None,
) -> RunReport:
    """The daily flow. Revalidates stale inputs once, then withholds if they stay stale."""
    orch = orchestration_id or str(uuid4())
    clock = clock or (lambda: now)
    report = RunReport(run_id=orch, status="ok")
    _research(runner, season, week)

    def current() -> tuple[list[Snapshot], list[Kickoff]]:
        current_snaps, games = reload_inputs() if reload_inputs else (snapshots, kickoffs)
        report.sources = [{"kind": s.kind, "fetched_at": s.fetched_at.isoformat() if s.fetched_at else None}
                          for s in current_snaps]
        return current_snaps, games

    snapshots, kickoffs = current()
    first = check_freshness(snapshots, kickoffs, clock())
    if first:
        report.revalidated = True
        _research(runner, season, week, first)
        snapshots, kickoffs = current()
        still = check_freshness(snapshots, kickoffs, clock(), action="blocked")
        if still:
            report.flags = still
            report.status = "stale_inputs"
            report.items = build_items(
                bets=bets or [],
                lineups=lineups or [],
                slate_rows=slate_rows or [],
                stale=True,
                stale_reason="stale after revalidation: " + ", ".join(f.kind for f in still),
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
        report.resolutions = refreshed.get("resolutions", [])
        bets = refreshed.get("bets", bets)
        lineups = refreshed.get("lineups", lineups)
        slate_rows = refreshed.get("slate_rows", slate_rows)
        if "debates" in refreshed:
            debates = refreshed["debates"]
        if "veto_ids" in refreshed:
            veto_ids = refreshed["veto_ids"]

    if reload_inputs:
        snapshots, kickoffs = current()
        expired = check_freshness(snapshots, kickoffs, clock())
        if expired:
            report.flags = expired
            report.status = "stale_inputs"

    report.items = build_items(
        bets=bets or [],
        lineups=lineups or [],
        slate_rows=slate_rows or [],
        debate_by_ref=debates,
        veto_ids=veto_ids,
        stale=report.status == "stale_inputs",
        stale_reason="expired during review: " + ", ".join(f.kind for f in report.flags),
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


def load_and_run(season: int, week: int) -> RunReport:
    """A task covers this attempt; the workflow registry logs the individual phases."""
    from .workspace import finish_task, post_task

    orch = str(uuid4())
    task = post_task(orch, "summary", {"season": season, "week": week}, owner="orchestrator")
    try:
        report = _run_card(season, week, orch)
    except Exception:
        finish_task(task, "orchestrator", "failed")
        raise
    finish_task(task, "orchestrator", "blocked" if report.status == "stale_inputs" else "done")
    return report


def _run_card(season: int, week: int, orch: str) -> RunReport:

    from .. import workflow
    from ..db import read_sql
    from ..rebuild import newest_run
    from .history import load_history
    from .review import review_pool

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
    if not kickoffs or newest is None or newest[1:] != (len(kickoffs), len(kickoffs)):
        raise RuntimeError(f"no complete simulation for {season} week {week}")
    sim_run = newest[0]
    bets = _bets(sim_run)
    lineups, slate_rows = _lineups(season, week, sim_run)

    def phases(name: str) -> str:
        slate = "main" if name == "dfs" else None
        ctx = workflow.Context(season, week, slate=slate, odds_refreshed=True)
        return workflow.run_phase(name, ctx)

    def after() -> dict:
        if newest_run(season, week) != newest:
            raise RuntimeError("simulation changed during generation; rerun card")
        fresh_bets = _bets(sim_run)
        fresh_lineups, fresh_slate = _lineups(season, week, sim_run)
        if len(fresh_lineups) != 150 or not fresh_slate:
            raise RuntimeError(f"expected 150 Main lineups for {sim_run}, got {len(fresh_lineups)}")
        history = load_history(season, week, sim_run)
        decisions, vetoes, resolutions = review_pool(sim_run, fresh_bets, fresh_lineups, history)
        return {
            "bets": fresh_bets,
            "lineups": fresh_lineups,
            "slate_rows": fresh_slate,
            "debates": decisions,
            "veto_ids": vetoes,
            "resolutions": resolutions,
        }

    report = execute(
        season, week, now=now, snapshots=snapshots, kickoffs=kickoffs,
        runner=workflow.run_cli, bets=bets, lineups=lineups, slate_rows=slate_rows,
        run_phases=phases, sim_run_id=sim_run,
        reload_inputs=reload, after_phases=after,
        orchestration_id=orch, clock=lambda: datetime.now(UTC),
    )
    _persist(report, season, week)
    report.csv_path = _write_card_csv(report, season, week)
    return report


def _write_card_csv(report: RunReport, season: int, week: int) -> str | None:
    """DK upload for the published cut. Nothing is written when every lineup was withheld."""
    from pathlib import Path

    from ..dfs.parse import upload_filename
    from .card import write_upload_csv

    if not any(i["kind"] == "lineup" and i["status"] == "published" for i in report.items):
        return None
    rid = report.items[0]["run_id"]
    _, slate_rows = _lineups(season, week, rid)
    slate_id = f"{season}_{week:02d}_main"
    path = Path("data") / "dfs" / report.run_id / "dk" / "main" / upload_filename(slate_id, report.run_id, "card")
    write_upload_csv(path, report.items, slate_rows)
    return str(path)


def _persist(report: RunReport, season: int, week: int) -> None:
    """Commit transcripts, flips and the whole cut together, preserving locked picks."""
    from ..db import conn
    from .debate import record_resolution
    from .workspace import insert_card_row, log_event

    with conn() as c, c.cursor() as cur:
        cur.execute("select pg_advisory_xact_lock(%s, %s)", (season, week))
        cur.execute("""
            select id::text, ref_key, status, game_id, payload, graded_at
            from ops.agent_card where season=%s and week=%s and status <> 'superseded'
            for update
        """, (season, week))
        columns = [d.name for d in cur.description]
        previous = [dict(zip(columns, r)) for r in cur.fetchall()]
        now = datetime.now(UTC)
        locked = {r["ref_key"] for r in previous
                  if r["graded_at"] or (r["payload"].get("kickoff") and _locked(r["payload"], now))}
        previous = [r for r in previous if r["ref_key"] not in locked]
        by_ref = {r["ref_key"]: r["id"] for r in previous}
        report.items = [i for i in report.items if i["ref_key"] not in locked]
        report.events = _events(previous, report.items, season, week)
        for resolution, gid, key in report.resolutions:
            record_resolution(resolution, season=season, week=week, game_id=gid,
                              run_id=report.run_id, cursor=cur, cache_key=key)
        cur.execute("update ops.agent_card set status='superseded' where id=any(%s::uuid[])",
                    (list(by_ref.values()),))
        for item in report.items:
            item.update(season=season, week=week, orchestration_run_id=report.run_id,
                        supersedes_id=by_ref.get(item["ref_key"]))
            item["basis"]["inputs"] = report.sources
            insert_card_row(item, cursor=cur)
        for event in report.events:
            log_event(actor="orchestrator", type="conclusion_flipped", reason=event["reason"],
                      before=event["before"], after=event["after"], run_id=report.run_id,
                      season=season, week=week, game_id=event["game_id"],
                      dataset_refs=report.sources, cursor=cur)
        log_event(actor="orchestrator", type="card_run", reason=report.status,
                  after={"published": report.n_published, "withheld": report.n_withheld,
                         "needs_human": report.n_human, "flags": [f.model_dump() for f in report.flags]},
                  run_id=report.run_id, season=season, week=week,
                  dataset_refs=report.sources, cursor=cur)
        if report.status != "stale_inputs":
            _verify_candidates(cur, season, week, report.items)


def _locked(payload: dict, now: datetime) -> bool:
    kickoff = payload.get("kickoff")
    return not kickoff or datetime.fromisoformat(kickoff) <= now


def _verify_candidates(cur, season: int, week: int, items: list[dict]) -> None:
    """The market, sim and availability can change during a build or human review."""
    from .freshness import enforce

    if flags := enforce(season, week):
        raise RuntimeError("expired inputs: " + ", ".join(f.kind for f in flags))
    cur.execute("""
        select run_id::text from model.sim_runs where season=%s and week=%s
        order by created_at desc limit 1
    """, (season, week))
    newest = cur.fetchone()
    cur.execute("""
        select m.game_id,m.id from model.market_lines_latest m join raw.schedules s using(game_id)
        where s.season=%s and s.week=%s and s.result is null
          and ((s.gameday + case when s.location='Neutral' then time '00:00'
               else nullif(trim(s.gametime),'')::time end) at time zone 'America/New_York') > clock_timestamp()
    """, (season, week))
    quotes = dict(cur.fetchall())
    cur.execute("""
        select player_id from raw.player_overrides where season=%s and week=%s
          and lower(status) in ('out','ir','doubtful')
    """, (season, week))
    inactive = {row[0] for row in cur.fetchall()}
    now = datetime.now(UTC)
    for item in items:
        if item["status"] == "withheld":
            continue
        p = item["payload"]
        if not newest or item["run_id"] != newest[0] or _locked(p, now):
            raise RuntimeError(f"{item['ref_key']}: run changed or kickoff passed")
        if item["kind"] == "bet":
            if not p.get("market_line_id") or quotes.get(item["game_id"]) != p["market_line_id"]:
                raise RuntimeError(f"{item['ref_key']}: quote changed")
        elif inactive.intersection(p["player_ids"]):
            raise RuntimeError(f"{item['ref_key']}: player availability changed")


def _bets(run_id: str) -> list[dict]:
    from ..db import read_sql

    df = read_sql(
        """
        select e.ref_id as game_id, e.market_type, e.side, e.edge::float8 as edge,
               e.market_line_id, m.captured_at, r.created_at as sim_at,
               p.mean_spread::float8, p.mean_total::float8,
               (s.gameday + case when s.location='Neutral' then time '00:00'
                            else nullif(btrim(s.gametime), '')::time end)
                  at time zone 'America/New_York' as kickoff,
               (select string_agg(coalesce(detail,check_name), '; ' order by check_name)
                from model.sim_checks c where c.run_id=e.run_id and c.game_id=e.ref_id
                  and not c.passed and check_name in ('spread_gap_vs_market','total_gap_vs_market')) as gap,
               e.kelly_fraction::float8 as kelly_fraction, e.price,
               m.spread_line::float8, m.total_line::float8, s.home_team, s.away_team, s.gameday,
               case
                 when s.game_id is null or s.gameday is null or s.result is not null
                   or nullif(trim(s.gametime),'') is null then true
                 else (
                   (s.gameday::timestamp + case when s.location='Neutral' then time '00:00'
                     else nullif(btrim(s.gametime), '')::time end)
                     at time zone 'America/New_York'
                 ) <= now()
               end as started,
               exists (select 1 from model.sim_checks c where c.run_id=e.run_id
                       and c.game_id=e.ref_id and c.severity='invariant' and c.passed)
               and not exists (
                 select 1 from model.sim_checks c
                 where c.run_id = e.run_id and (c.game_id = e.ref_id or c.game_id is null)
                   and c.passed = false and c.severity = 'invariant'
               ) as checks_ok,
               (
                 select string_agg(distinct c.check_name, '; ')
                 from model.sim_checks c
                 where c.run_id = e.run_id and c.game_id = e.ref_id
                   and c.passed = false and c.severity = 'invariant'
               ) as check_reason
        from model.edges_latest e
        join model.sim_runs r using(run_id)
        join model.proj_games p on p.run_id=e.run_id and p.game_id=e.ref_id
        join model.market_lines_latest m on m.id = e.market_line_id and m.game_id=e.ref_id
        left join raw.schedules s on s.game_id = e.ref_id
        where e.run_id = %s and e.edge >= 0.03
        order by e.edge desc, e.ref_id, e.market_type, e.side
        """,
        (run_id,),
    )
    if df.is_empty():
        return []
    bets = []
    for row in df.iter_rows(named=True):
        for key in ("kickoff", "captured_at"):
            if row[key]:
                row[key] = row[key].isoformat()
        bets.append(annotate_bet(row))
    return bets


def _lineups(season: int, week: int, run_id: str) -> tuple[list[dict], list[dict]]:
    from ..db import read_sql
    from ..dfs.validate import assert_valid
    from ..ingest.dk_salaries import parse_game_info

    slate = f"{season}_{week:02d}_main"
    salaries = read_sql(
        """
        select d.player_dk_id::text, d.name, d.position, d.roster_position,
               d.team, d.salary, d.game_info, d.player_id, o.status
        from raw.dk_salaries d left join raw.player_overrides o
          on o.player_id=d.player_id and o.season=%s and o.week=%s
        where d.site = 'dk' and d.slate_id = %s
        """,
        (season, week, slate),
    )
    rows = [] if salaries.is_empty() else list(salaries.iter_rows(named=True))
    built = read_sql(
        """
        select lineup_id::text as lineup_id, lineup::text, salary_used, proj_fpts::float8,
               sim_roi::float8, sim_win_pct::float8, d.created_at as built_at, r.created_at as sim_at
        from model.dfs_lineups d join model.sim_runs r using(run_id)
        where run_id = %s and slate_id = %s and site='dk' and construction='mass'
        order by lineup_id
        """,
        (run_id, slate),
    )
    lineups = []
    if not built.is_empty():
        schedule = read_sql("""
            select away_team, home_team,
                   (gameday + nullif(trim(gametime),'')::time)
                     at time zone 'America/New_York' as kickoff
            from raw.schedules where season=%s and week=%s
        """, (season,week))
        starts = {(r["away_team"],r["home_team"]):r["kickoff"] for r in schedule.to_dicts()}
        times = [starts.get(parse_game_info(r["game_info"])) for r in rows]
        if not times or not all(times):
            raise RuntimeError("missing kickoff on DraftKings Main slate")
        kickoff = min(times)
        by_dk = {r["player_dk_id"]: r for r in rows}
        for raw in built.iter_rows(named=True):
            body = raw["lineup"] or {}
            if isinstance(body, str):
                import json
                body = json.loads(body)
            players = body.get("players") or []
            ids = [str(p["dk_id"]) for p in players]
            roster = [by_dk[dk] for dk in ids]
            blocked = None
            if kickoff <= datetime.now(UTC):
                blocked = "Main slate already started"
            elif any((r["status"] or "").lower() in ("ir", "out", "doubtful") for r in roster):
                blocked = "Unavailable player in lineup"
            if raw["sim_roi"] is None or raw["proj_fpts"] is None:
                raise RuntimeError("incomplete Main lineup simulation")
            lineups.append({
                "lineup_id": raw["lineup_id"],
                "dk_ids": ids,
                "player_ids": [r["player_id"] for r in roster],
                "slots": [p.get("slot") for p in players],
                "names": [r["name"] for r in roster],
                "salary_used": raw["salary_used"],
                "proj_fpts": raw["proj_fpts"],
                "sim_roi": raw["sim_roi"], "sim_win_pct": raw["sim_win_pct"],
                "built_at": raw["built_at"], "sim_at": raw["sim_at"],
                "blocked": blocked, "kickoff": kickoff.isoformat(),
                "slate": slate,
            })
        assert_valid(lineups, rows)
    return lineups, rows


def revalidate(season: int, week: int) -> list[StaleFlag]:
    """Pull odds and injury status once, then report what is still stale."""
    from datetime import UTC

    from .. import workflow

    _research(workflow.run_cli, season, week, force_odds=True)
    return enforce_safe(season, week, datetime.now(UTC))


def enforce_safe(season: int, week: int, now: datetime) -> list[StaleFlag]:
    from .freshness import enforce
    return enforce(season, week, now)


def apply_decision(card_id: str, decision: str) -> str:
    """Operator keep/drop on a needs_human row. Inserts a new version; payload is copied."""
    from ..db import conn
    from .workspace import insert_card_row, log_event, supersede_card

    if decision not in ("keep", "drop"):
        raise ValueError("decision must be keep or drop")
    with conn() as c, c.cursor() as cur:
        cur.execute("""
            select season, week, kind, run_id::text, orchestration_run_id::text, slate,
                   game_id, ref_key, payload, basis, confidence
            from ops.agent_card where id = %s::uuid and status='needs_human' for update
        """, (card_id,))
        values = cur.fetchone()
        if not values:
            raise RuntimeError("no pending decision for this card row")
        row = dict(zip([d.name for d in cur.description], values))
        row.update(status="published" if decision == "keep" else "withheld",
                   supersedes_id=card_id, reason=f"operator {decision}")
        if decision == "keep":
            _verify_candidates(cur, row["season"], row["week"], [row])
        supersede_card(card_id, cursor=cur)
        written = insert_card_row(row, cursor=cur)
        log_event(actor="operator", type="human_decision", reason=row["reason"],
                  before={"status": "needs_human", "id": card_id},
                  after={"status": row["status"], "id": written},
                  season=row["season"], week=row["week"], game_id=row["game_id"],
                  run_id=row["orchestration_run_id"], debate_id=row["basis"].get("debate_id"),
                  dataset_refs=row["basis"].get("inputs"), cursor=cur)
        return written
