"""The daily card: bets and lineups that survived freshness and debate.

Sub-threshold edges are omitted (same 3% bar as the board). Failures are withheld
with a reason. needs_human is a status, not a guess. Published lineups are
re-checked with the DK validator before a CSV is written.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from ..dfs.validate import validate_lineup

EDGE_MIN = 0.03
FLAT_STAKE = 1.0


def _bet_key(bet: dict) -> str:
    return f"bet:{bet['game_id']}:{bet['market_type']}:{bet['side']}"


def _signed_line(number: float) -> str:
    if number == 0:
        return "PK"
    text = f"{abs(number):.1f}".rstrip("0").rstrip(".")
    return f"+{text}" if number > 0 else f"-{text}"


def annotate_bet(row: dict) -> dict:
    """Fill line and pick_label from the market line and the two teams.

    `started` and `checks_ok` are left as the query set them. A missing kickoff
    counts as started so a bet cannot publish without a schedule row.
    """
    out = dict(row)
    if out.get("gameday") is None and "started" not in out:
        out["started"] = True
    if out.get("pick_label"):
        return out
    market = out.get("market_type")
    side = out.get("side")
    home = out.get("home_team") or "home"
    away = out.get("away_team") or "away"
    if market == "spread" and out.get("spread_line") is not None:
        home_number = -float(out["spread_line"])
        number = home_number if side == "home" else -home_number
        team = home if side == "home" else away
        out["line"] = number
        out["pick_label"] = f"{team} {_signed_line(number)}"
    elif market == "total" and out.get("total_line") is not None:
        total = float(out["total_line"])
        word = "Over" if side == "over" else "Under"
        out["line"] = total
        out["pick_label"] = f"{word} {total:.1f}"
    elif market == "moneyline":
        team = home if side == "home" else away
        out["line"] = 0
        out["pick_label"] = f"{team} ML"
    else:
        out["pick_label"] = f"{away}@{home} {market} {side}"
    return out


def ids_to_supersede(live: list[dict], items: list[dict]) -> list[str]:
    """Live card ids whose ref is absent from the new card. Those rows must not stay published."""
    keep = {item["ref_key"] for item in items}
    return [row["id"] for row in live if row.get("ref_key") not in keep]


def _lineup_key(lineup: dict) -> str:
    return "lineup:" + str(lineup.get("lineup_id") or lineup.get("id"))


def build_items(
    *,
    bets: list[dict],
    lineups: list[dict],
    slate_rows: list[dict],
    debate_by_ref: dict[str, dict] | None = None,
    stale: bool = False,
    stale_reason: str = "",
    veto_ids: set[str] | None = None,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    """One dict per card row. status is published, withheld, or needs_human."""
    debates = debate_by_ref or {}
    veto_ids = veto_ids or set()
    items: list[dict[str, Any]] = []

    for bet in bets:
        edge = bet.get("edge")
        if edge is None or float(edge) < EDGE_MIN:
            continue
        ref = _bet_key(bet)
        payload = {
            "market_type": bet["market_type"],
            "market_line_id": bet.get("market_line_id"),
            "kickoff": bet.get("kickoff"),
            "captured_at": bet.get("captured_at"),
            "side": bet["side"],
            "line": bet.get("line"),
            "price": bet.get("price"),
            "edge": float(edge),
            "pick_label": bet.get("pick_label"),
            "stake_kelly": bet.get("kelly_fraction"),
            "stake_flat": FLAT_STAKE,
        }
        basis = {"run_id": run_id, "debate_id": None, "evidence": bet.get("evidence") or []}
        status, reason = "published", None
        if stale:
            status, reason = "withheld", stale_reason or "stale inputs"
        elif bet.get("started"):
            status, reason = "withheld", "game already started"
        elif bet.get("checks_ok") is False:
            status, reason = "withheld", bet.get("check_reason") or "sim check failed"
        else:
            decision = debates.get(ref) or debates.get(bet.get("game_id") or "")
            if decision:
                basis["debate_id"] = decision.get("debate_id")
                reason = decision.get("reason")
                if decision.get("status") == "needs_human":
                    status, reason = "needs_human", decision.get("reason") or "debate tied"
                elif decision.get("status") == "withheld":
                    status, reason = "withheld", decision.get("reason") or "debate rejected the bet"
        items.append({
            "kind": "bet",
            "status": status,
            "ref_key": ref,
            "game_id": bet.get("game_id"),
            "payload": payload,
            "basis": basis,
            "reason": reason,
            "confidence": (debates.get(ref) or {}).get("confidence", bet.get("confidence")),
            "run_id": run_id,
        })

    slate = {str(r.get("player_dk_id")): r for r in slate_rows if r.get("player_dk_id")}
    for lineup in lineups:
        ref = _lineup_key(lineup)
        ids = [str(d) for d in (lineup.get("dk_ids") or [])]
        payload = {
            "dk_ids": ids,
            "player_ids": lineup.get("player_ids") or [],
            "kickoff": lineup.get("kickoff"),
            "sim_roi": lineup.get("sim_roi"),
            "sim_win_pct": lineup.get("sim_win_pct"),
            "slots": lineup.get("slots") or [],
            "salary_used": lineup.get("salary_used"),
            "proj_fpts": lineup.get("proj_fpts"),
            "names": lineup.get("names") or [],
        }
        decision = debates.get(ref) or {}
        basis = {"run_id": run_id, "debate_id": decision.get("debate_id"),
                 "evidence": lineup.get("evidence") or {}}
        status, reason = "published", None
        if stale:
            status, reason = "withheld", stale_reason or "stale inputs"
        elif lineup.get("blocked"):
            status, reason = "withheld", lineup["blocked"]
        elif veto_ids.intersection(ids) or veto_ids.intersection(set(lineup.get("player_ids") or [])):
            status, reason = "withheld", "lineup includes a vetoed player"
        elif not slate:
            status, reason = "withheld", "missing salary slate"
        else:
            problems = validate_lineup(
                {"dk_ids": ids, "slots": lineup.get("slots") or [],
                 "salary_used": lineup.get("salary_used")},
                slate,
                lineup.get("slate_type") or "classic",
            )
            if problems:
                status, reason = "withheld", "; ".join(problems)
            else:
                if decision:
                    reason = decision.get("reason")
                    if decision.get("status") == "needs_human":
                        status, reason = "needs_human", decision.get("reason") or "lineup cut is tied"
                    elif decision.get("status") == "withheld":
                        status, reason = "withheld", decision.get("reason") or "debate cut the lineup"
        items.append({
            "kind": "lineup",
            "status": status,
            "ref_key": ref,
            "game_id": None,
            "slate": lineup.get("slate"),
            "payload": payload,
            "basis": basis,
            "reason": reason,
            "confidence": decision.get("confidence", lineup.get("confidence")),
            "run_id": run_id,
        })
    return items


def upload_rows(items: list[dict], slate_rows: list[dict]) -> list[list[str]]:
    """DK upload cells for published lineups. Name (id) per slot. Header is the caller's."""
    by_id = {str(r.get("player_dk_id")): r for r in slate_rows}
    rows = []
    for item in items:
        if item["kind"] != "lineup" or item["status"] != "published":
            continue
        cells = []
        for dk in item["payload"]["dk_ids"]:
            row = by_id.get(str(dk))
            name = (row or {}).get("name") or dk
            cells.append(f"{name} ({dk})")
        rows.append(cells)
    return rows


def write_upload_csv(path: Path, items: list[dict], slate_rows: list[dict], *, showdown: bool = False) -> int:
    from ..dfs.validate import assert_valid

    assert_valid([i["payload"] for i in items if i["kind"] == "lineup" and i["status"] == "published"],
                 slate_rows, "showdown" if showdown else "classic")
    header = ["CPT", "FLEX", "FLEX", "FLEX", "FLEX", "FLEX"] if showdown else [
        "QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "DST"]
    body = upload_rows(items, slate_rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(body)
    return len(body)


def diff_flips(previous: list[dict], current: list[dict]) -> list[dict]:
    """Published conclusions that changed. previous/current are card item dicts."""
    before = {i["ref_key"]: i for i in previous if i["status"] == "published"}
    after = {i["ref_key"]: i for i in current}
    events = []
    for key in sorted(set(before) | {k for k, i in after.items() if i["status"] == "published"}):
        old, new = before.get(key), after.get(key)
        new_published = new if new and new["status"] == "published" else None
        if old is None and new_published is None:
            continue
        if old is not None and new_published is not None and old.get("payload") == new_published.get("payload"):
            continue
        landed = new if new is not None else None
        events.append({
            "ref_key": key,
            "game_id": (landed or old or {}).get("game_id"),
            "before": None if old is None else {"status": "published", "payload": old["payload"]},
            "after": None if landed is None else {
                "status": landed["status"], "payload": landed["payload"], "reason": landed.get("reason"),
            },
        })
    return events


def grade_bets(card_rows: list[dict], result_rows: list[dict], *, ungated: bool = False) -> list[dict]:
    """Match exactly one result per quoted bet. A push is a settled, zero-P&L row."""
    statuses = {"published", "withheld", "needs_human"} if ungated else {"published"}
    index: dict[tuple, list[dict]] = {}
    for row in result_rows:
        if row.get("predated_kickoff") is not True:
            continue
        key = (row.get("run_id"), row.get("market_line_id"), row.get("ref_id"),
               row.get("market_type"), row.get("side"))
        index.setdefault(key, []).append(row)
    graded = []
    for item in card_rows:
        if item.get("kind") != "bet" or item.get("status") not in statuses:
            continue
        payload = item.get("payload") or {}
        ref = item["ref_key"]
        key = (item.get("run_id"), payload.get("market_line_id"), item.get("game_id"),
               payload.get("market_type"), payload.get("side"))
        if not all(key):
            raise RuntimeError(f"{ref}: missing run_id, market_line_id, game, market or side")
        hits = index.get(key, [])
        if len(hits) != 1:
            raise RuntimeError(f"{ref}: missing or ambiguous original result for {key}")
        hit = hits[0]
        # The card displays the selected team's handicap; results use home margin.
        line = hit.get("line")
        if line is not None and hit["market_type"] == "spread" and hit["side"] == "home":
            line = -line
        if (line is None or line != payload.get("line") or not hit.get("price")
                or hit["price"] != payload.get("price")):
            raise RuntimeError(f"{ref}: line or price does not match the original bet")
        if (hit.get("pnl") is None or "outcome" not in hit or hit["outcome"] not in (0, 1, None)
                or (hit["outcome"] is None) != (hit["pnl"] == 0)):
            raise RuntimeError(f"{ref}: missing or inconsistent settlement")
        if payload.get("stake_flat") != FLAT_STAKE or payload.get("stake_kelly") is None:
            raise RuntimeError(f"{ref}: missing or invalid flat/quarter-Kelly stake")
        kelly = float(payload["stake_kelly"])  # already quartered in market.edge
        if not 0 <= kelly <= 1:
            raise RuntimeError(f"{ref}: invalid quarter-Kelly stake")
        graded.append({
            "id": item["id"], "ref_key": ref, "outcome": hit["outcome"],
            "pnl": float(hit["pnl"]), "stake_kelly": kelly, "pnl_kelly": kelly * float(hit["pnl"]),
            "clv_points": hit.get("clv_points"), "actual_fpts": None,
        })
    return graded


def _before_kickoff(item: dict, game: dict | None) -> bool:
    from datetime import datetime

    from ..results.grade import kickoff_at

    if not game or not game.get("gameday") or (
        not game.get("gametime") and game.get("location") != "Neutral"
    ):
        raise RuntimeError(f"{item['ref_key']}: missing kickoff")
    kickoff = kickoff_at(game["gameday"], game.get("gametime"), game.get("location"))
    frozen = item["payload"].get("kickoff")
    if frozen:
        # The slate may have locked earlier than this individual slot's game.
        cutoff = datetime.fromisoformat(frozen) if isinstance(frozen, str) else frozen
        if not cutoff.tzinfo:
            raise RuntimeError(f"{item['ref_key']}: missing kickoff timezone")
        kickoff = min(kickoff, cutoff)
    if not item.get("run_created_at") or item["run_created_at"] > item["created_at"]:
        raise RuntimeError(f"{item['ref_key']}: missing original sim at publication")
    if item["created_at"] >= kickoff:
        if item["status"] == "published":
            raise RuntimeError(f"{item['ref_key']}: published at or after kickoff")
        return False  # already-started games were never bettable, even without the gates
    return True


def _grade_lineup(item: dict, actuals: dict, games: dict) -> dict | None:
    from ..dfs.validate import CLASSIC_SLOTS, SHOWDOWN_SLOTS
    from ..results.dfs_grade import _slot_from_index

    payload = item["payload"]
    players = payload.get("player_ids") or []
    slots = [str(s).upper().rstrip("0123456789") for s in payload.get("slots") or []]
    if (slots not in (CLASSIC_SLOTS, SHOWDOWN_SLOTS) or len(players) != len(slots)
            or len(payload.get("dk_ids") or []) != len(slots)
            or len(set(players)) != len(slots) or not all(players)):
        raise RuntimeError(f"{item['ref_key']}: incomplete DK roster on {item['slate']}")
    total = 0.0
    for pid, slot in zip(players, slots, strict=True):
        pts, _ = _slot_from_index(pid, actuals)
        gid = (actuals.get(pid) or {}).get("game_id")
        if pts is None or not gid:
            raise RuntimeError(f"{item['ref_key']}: missing final DK points for {pid} ({gid})")
        if not _before_kickoff(item, games.get(gid)):
            return None
        total += pts * (1.5 if slot == "CPT" else 1)
    return {
        "id": item["id"], "ref_key": item["ref_key"], "actual_fpts": total,
        "outcome": None, "pnl": None, "clv_points": None,
    }


def _persist_grades(graded: list[dict], *, season: int, week: int, run_id: str | None,
                    summary: dict) -> None:
    """One transaction: a concurrent supersession invalidates the entire batch."""
    from ..db import conn
    from .workspace import log_event

    with conn() as c, c.cursor() as cur:
        cur.execute("select pg_advisory_xact_lock(%s, %s)", (season, week))
        if graded:
            cur.executemany(
                """
                update ops.agent_card
                set outcome = %(outcome)s, pnl = %(pnl)s, clv_points = %(clv_points)s,
                    actual_fpts = %(actual_fpts)s, graded_at = now()
                where id = %(id)s::uuid and status = 'published'
                """,
                graded,
            )
            if cur.rowcount != len(graded):
                raise RuntimeError("published card changed while grading; retry")
        log_event(actor="grade", type="card_graded", reason="Card vs. original sim candidates",
                  after=summary, season=season, week=week, run_id=run_id, cursor=cur)


def grade_week(season: int, week: int, *, games: dict | None = None,
               run_id: str | None = None) -> dict[str, Any]:
    """Compare the final cut to the same sim's frozen pre-gate pool, at the same quotes."""
    from psycopg.errors import UndefinedTable

    from ..db import read_sql
    from ..results import grade, slate_actuals

    try:
        card = read_sql(
            """
            select c.id::text, c.kind, c.status, c.game_id, c.ref_key, c.payload,
                   c.slate, c.run_id::text, c.created_at, r.created_at as run_created_at
            from ops.agent_card c
            left join model.sim_runs r on r.run_id = c.run_id and r.season = c.season and r.week = c.week
            where c.season = %s and c.week = %s and c.status in ('published','withheld','needs_human')
              and (%s::uuid is null or c.run_id = %s::uuid)
            """,
            (season, week, run_id, run_id),
        )
    except UndefinedTable as e:
        if "ops.agent_card" in str(e):
            return {"skipped": "ops.agent_card is not migrated"}
        raise
    if card.is_empty():
        return {"skipped": "no card for this week/run"}
    games = grade.final_games(season, week) if games is None else games
    rows = card.to_dicts()
    bets = [r for r in rows if r["kind"] == "bet" and _before_kickoff(r, games.get(r["game_id"]))]
    for bet in bets:
        if not bet["payload"].get("market_line_id"):
            raise RuntimeError(f"{bet['ref_key']}: missing market_line_id")
    raw = grade_bets(bets, grade.card_results(bets, games), ungated=True)
    lineups = [r for r in rows if r["kind"] == "lineup"]
    if lineups:
        actuals = slate_actuals.index(season, week)
        for item in lineups:
            if not (item.get("slate") or "").startswith(f"{season}_{week:02d}_"):
                raise RuntimeError(f"{item['ref_key']}: missing or wrong DK slate")
            graded = _grade_lineup(item, actuals, games)
            if graded is not None:
                raw.append(graded)
    published = {r["id"] for r in rows if r["status"] == "published"}
    kept = [row for row in raw if row["id"] in published]
    summary = record_summary(kept)
    summary.update({f"baseline_{k}": v for k, v in record_summary(raw).items()})
    _persist_grades(kept, season=season, week=week, run_id=run_id, summary=summary)
    return {**summary, "graded": len(kept)}


def record_summary(graded: list[dict], baseline_pnl: list[float] | None = None) -> dict[str, Any]:
    """ROI is total profit over total stake, including pushes in both denominators."""
    bets = [g for g in graded if g.get("pnl") is not None]
    wins = sum(g["outcome"] == 1 for g in bets)
    losses = sum(g["outcome"] == 0 for g in bets)
    kelly_stake = sum(g["stake_kelly"] for g in bets)
    kelly_pnl = sum(g["pnl_kelly"] for g in bets)
    clvs = [float(g["clv_points"]) for g in bets if g.get("clv_points") is not None]
    lineup_pts = [float(g["actual_fpts"]) for g in graded if g.get("actual_fpts") is not None]
    summary = {
        "wins": wins,
        "losses": losses,
        "pushes": len(bets) - wins - losses,
        "flat_roi": sum(g["pnl"] for g in bets) / len(bets) if bets else None,
        "kelly_roi": kelly_pnl / kelly_stake if kelly_stake else None,
        "mean_clv": (sum(clvs) / len(clvs)) if clvs else None,
        "lineup_actual_mean": (sum(lineup_pts) / len(lineup_pts)) if lineup_pts else None,
        "n_bets": len(bets),
        "n_lineups": len(lineup_pts),
    }
    if baseline_pnl is not None:
        summary["baseline_flat_roi"] = sum(baseline_pnl) / len(baseline_pnl) if baseline_pnl else None
    return summary
