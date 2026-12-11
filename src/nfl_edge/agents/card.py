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
            "confidence": bet.get("confidence"),
            "run_id": run_id,
        })

    slate = {str(r.get("player_dk_id")): r for r in slate_rows if r.get("player_dk_id")}
    for lineup in lineups:
        ref = _lineup_key(lineup)
        ids = [str(d) for d in (lineup.get("dk_ids") or [])]
        payload = {
            "dk_ids": ids,
            "slots": lineup.get("slots") or [],
            "salary_used": lineup.get("salary_used"),
            "proj_fpts": lineup.get("proj_fpts"),
            "names": lineup.get("names") or [],
        }
        basis = {"run_id": run_id, "debate_id": None}
        status, reason = "published", None
        if stale:
            status, reason = "withheld", stale_reason or "stale inputs"
        elif veto_ids.intersection(ids) or veto_ids.intersection(set(lineup.get("player_ids") or [])):
            status, reason = "withheld", "lineup includes a vetoed player"
        else:
            problems = validate_lineup(
                {"dk_ids": ids, "slots": lineup.get("slots") or [],
                 "salary_used": lineup.get("salary_used")},
                slate,
                lineup.get("slate_type") or "classic",
            ) if slate else []
            if problems:
                status, reason = "withheld", "; ".join(problems)
            else:
                decision = debates.get(ref)
                if decision:
                    basis["debate_id"] = decision.get("debate_id")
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
            "confidence": lineup.get("confidence"),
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


def grade_bets(card_rows: list[dict], result_rows: list[dict]) -> list[dict]:
    """Match published bets to model.results (last snapshot). Lineups take actual_fpts when given."""
    index = {}
    for row in result_rows:
        if row.get("is_last_snapshot") is False:
            continue
        key = (row.get("ref_id") or row.get("game_id"), row.get("market_type"), row.get("side"))
        index[key] = row
    graded = []
    for item in card_rows:
        if item.get("status") not in ("published", "superseded"):
            continue
        payload = item.get("payload") or {}
        if item.get("kind") == "bet":
            hit = index.get((item.get("game_id"), payload.get("market_type"), payload.get("side")))
            if hit is None:
                continue
            graded.append({
                "id": item.get("id"),
                "ref_key": item.get("ref_key"),
                "outcome": hit.get("outcome"),
                "pnl": hit.get("pnl"),
                "clv_points": hit.get("clv_points"),
                "actual_fpts": None,
            })
        elif item.get("kind") == "lineup" and item.get("actual_fpts") is not None:
            graded.append({
                "id": item.get("id"),
                "ref_key": item.get("ref_key"),
                "outcome": None,
                "pnl": None,
                "clv_points": None,
                "actual_fpts": item.get("actual_fpts"),
            })
    return graded


def grade_week(season: int, week: int, baseline_pnl: list[float] | None = None) -> dict[str, Any]:
    """Fill graded columns on this week's published card and return the side-by-side record."""
    from ..db import execute, read_sql

    try:
        card = read_sql(
            """
            select id::text as id, kind, status, game_id, ref_key, payload
            from ops.agent_card
            where season = %s and week = %s and status = 'published'
            """,
            (season, week),
        )
        results = read_sql(
            """
            select ref_id, market_type, side, outcome, pnl::float8 as pnl,
                   clv_points::float8 as clv_points, is_last_snapshot
            from model.results
            where run_id in (
              select distinct run_id from ops.agent_card
              where season = %s and week = %s and run_id is not null
            )
            """,
            (season, week),
        )
    except Exception as e:
        if "does not exist" in str(e):
            return {"skipped": "ops.agent_card is not migrated"}
        raise
    rows = [] if card.is_empty() else list(card.iter_rows(named=True))
    result_rows = [] if results.is_empty() else list(results.iter_rows(named=True))
    graded = grade_bets(rows, result_rows)
    for item in graded:
        if not item.get("id"):
            continue
        execute(
            """
            update ops.agent_card
            set outcome = %s, pnl = %s, clv_points = %s, actual_fpts = %s, graded_at = now()
            where id = %s::uuid
            """,
            (item["outcome"], item["pnl"], item["clv_points"], item["actual_fpts"], item["id"]),
        )
    summary = record_summary(graded, baseline_pnl)
    summary["graded"] = len(graded)
    return summary


def record_summary(graded: list[dict], baseline_pnl: list[float] | None = None) -> dict[str, Any]:
    """W-L, flat ROI, mean CLV, next to an optional ungated-sim pnl list."""
    bets = [g for g in graded if g.get("outcome") is not None or g.get("pnl") is not None]
    decided = [g for g in bets if g.get("outcome") in (0, 1)]
    wins = sum(1 for g in decided if g["outcome"] == 1)
    losses = sum(1 for g in decided if g["outcome"] == 0)
    pnls = [float(g["pnl"]) for g in bets if g.get("pnl") is not None]
    clvs = [float(g["clv_points"]) for g in bets if g.get("clv_points") is not None]
    lineup_pts = [float(g["actual_fpts"]) for g in graded if g.get("actual_fpts") is not None]
    base = [float(x) for x in (baseline_pnl or [])]
    return {
        "wins": wins,
        "losses": losses,
        "pushes": len(bets) - len(decided),
        "flat_roi": (sum(pnls) / len(pnls)) if pnls else None,
        "mean_clv": (sum(clvs) / len(clvs)) if clvs else None,
        "lineup_actual_mean": (sum(lineup_pts) / len(lineup_pts)) if lineup_pts else None,
        "baseline_flat_roi": (sum(base) / len(base)) if base else None,
        "n_bets": len(bets),
        "n_lineups": len(lineup_pts),
    }
