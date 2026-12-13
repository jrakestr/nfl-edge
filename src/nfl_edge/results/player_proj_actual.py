"""Projected vs actual DK points per player, from the kickoff-locked run of each game.

priors/calibration.py and priors/grade_feedback.py read earlier weeks of this table
when fitting as-of corrections. The bias report in this module lists candidates; it
does not apply them.

Residual = actual - projected, so a positive residual means we underproject.
Projection is model.proj_players on the newest run predating each game's kickoff (the rule
grade.run uses). A final game with no such run uses the earliest run that projected it,
so a played week is not dropped because the sim landed after kickoff. Pass attempts
are stored on the projection (`stat_summary.pass_att`). Older runs that only have them
in the draw file keep the graded value when that file is later removed. A run whose
note starts with `replay` is a historical rerun and is not the original forecast.
"""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import polars as pl

from ..config import ROOT
from ..db import execute, read_sql, upsert
from ..rebuild import games_missing_result
from .grade import kickoff_at, run_for_kickoff

ET = ZoneInfo("America/New_York")

POSITIONS = ("QB", "RB", "WR", "TE")
# Star = top N by projected DK mean within the position for the week. Fixed before looking
# at any result; do not tune against the residuals.
STAR_COUNTS = {"QB": 12, "RB": 24, "WR": 36, "TE": 12}
MIN_N = 30
KEY = ["run_id", "player_id"]
TABLE = "model.player_proj_actual"


def residual(actual: float, proj: float) -> float:
    return float(actual) - float(proj)


def _num(v) -> float | None:
    return None if v is None else float(v)


def _summary(row: dict) -> dict:
    s = row.get("stat_summary") or {}
    return json.loads(s) if isinstance(s, str) else s


def _mean_of(summary: dict, key: str) -> float | None:
    return _num((summary.get(key) or {}).get("mean"))


def _raw(stats: dict, key: str) -> float:
    v = stats.get(key)
    return 0.0 if v is None else float(v)


def assign_tiers(rows: list[dict]) -> list[dict]:
    """Add `tier` (star / rest): top STAR_COUNTS[position] by proj_dk_mean within the position."""
    by_pos: dict[str, list[dict]] = {}
    for r in rows:
        by_pos.setdefault(str(r.get("position")), []).append(r)
    star: set[int] = set()
    for pos, group in by_pos.items():
        n = STAR_COUNTS.get(pos, 0)
        ranked = sorted(group, key=lambda r: -(r.get("proj_dk_mean") or 0.0))
        star.update(id(r) for r in ranked[:n])
    return [{**r, "tier": "star" if id(r) in star else "rest"} for r in rows]


def _ts(ts: datetime) -> datetime:
    if getattr(ts, "tzinfo", None) is None:
        return ts.replace(tzinfo=ZoneInfo("UTC"))
    return ts


def _covers(run_id: str, game_id: str, games_by_run: dict[str, set[str]] | None) -> bool:
    if games_by_run is None:
        return True
    return game_id in games_by_run.get(str(run_id), set())


def _earliest_covering(
    ordered: list[dict], game_id: str, games_by_run: dict[str, set[str]] | None,
) -> str | None:
    """Earliest run that projected this game. No coverage map: every run covers every game."""
    for r in ordered:
        rid = str(r["run_id"])
        if _covers(rid, game_id, games_by_run):
            return rid
    return None


def game_runs(
    sched: list[dict],
    runs: list[dict],
    games_by_run: dict[str, set[str]] | None = None,
) -> tuple[dict[str, str], list[str], list[str]]:
    """game_id -> run. Newest pre-kickoff run that projected the game.

    A final game with no such run takes the earliest run that projected it.
    `games_by_run` omitted means every run projected every game.

    Returns (chosen, games with no projection, games taken from a post-kickoff run).
    """
    ordered = sorted(runs, key=lambda r: _ts(r["created_at"]))
    chosen: dict[str, str] = {}
    missing: list[str] = []
    late: list[str] = []
    for s in sched:
        if s.get("result") is None:
            continue
        gid = str(s["game_id"])
        kick = kickoff_at(s["gameday"], s.get("gametime"), s.get("location"))
        rid = run_for_kickoff(runs, kick)
        used_late = False
        if rid is not None and not _covers(rid, gid, games_by_run):
            prior = [
                r for r in ordered
                if _ts(r["created_at"]) < kick and _covers(r["run_id"], gid, games_by_run)
            ]
            rid = str(prior[-1]["run_id"]) if prior else None
        if rid is None:
            rid = _earliest_covering(ordered, gid, games_by_run)
            if rid is None:
                missing.append(gid)
                continue
            used_late = True
        if used_late:
            late.append(gid)
        chosen[gid] = rid
    return chosen, missing, late


def build_rows(
    season: int, week: int, proj: list[dict], actuals: dict[str, dict], weekly: dict[str, dict],
    drawstats: dict[tuple[str, str], dict], now: datetime | None = None,
) -> list[dict]:
    """One row per projected QB/RB/WR/TE. No weekly row -> had_opportunity false, actual null."""
    now = now or datetime.now(ET)
    base: list[dict] = []
    for p in proj:
        if p.get("position") not in POSITIONS:
            continue
        pid, rid = p["player_id"], str(p["run_id"])
        s = _summary(p)
        ds = drawstats.get((rid, pid)) or {}
        act = actuals.get(pid)
        stats = weekly.get(pid) or {}
        mean = _num(p.get("fpts_dk_mean"))
        actual_dk = None if act is None else _num(act.get("fpts_dk"))
        has = act is not None
        base.append({
            "run_id": rid, "player_id": pid, "season": int(season), "week": int(week),
            "game_id": p.get("game_id"), "team": p.get("team"), "position": p["position"],
            "had_opportunity": bool(act.get("had_opportunity")) if has else False,
            "proj_dk_mean": mean, "proj_dk_p50": _num(ds.get("p50_dk")),
            "actual_dk": actual_dk,
            "residual_dk": (None if actual_dk is None or mean is None
                            else residual(actual_dk, mean)),
            "proj_targets": _mean_of(s, "targets"), "proj_carries": _mean_of(s, "carries"),
            "proj_pass_att": _num(ds.get("pass_att_mean")) if ds.get("pass_att_mean") is not None
            else _mean_of(s, "pass_att"),
            "proj_pass_yds": _mean_of(s, "pass_yds"), "proj_rush_yds": _mean_of(s, "rush_yds"),
            "proj_rec_yds": _mean_of(s, "rec_yds"),
            "actual_targets": _raw(stats, "targets") if has else None,
            "actual_carries": _raw(stats, "carries") if has else None,
            "actual_pass_att": _raw(stats, "attempts") if has else None,
            "actual_pass_yds": _raw(stats, "passing_yards") if has else None,
            "actual_rush_yds": _raw(stats, "rushing_yards") if has else None,
            "actual_rec_yds": _raw(stats, "receiving_yards") if has else None,
            "graded_at": now,
        })
    return assign_tiers(base)


# ----------------------------------------------------------------------------- I/O
def skip(season: int, week: int, reason: str) -> dict:
    return {"skipped": True, "reason": reason, "season": season, "week": week, "n_rows": 0}


def missing_finals_reason(missing: list[str]) -> str:
    return f"waiting on {len(missing)} finals ({', '.join(missing)}); nothing written"


def _draw_stats(proj: list[dict]) -> dict[tuple[str, str], dict]:
    """DK p50 and mean pass attempts from parquet where it still exists; absent otherwise."""
    paths: dict[str, set[str]] = {}
    for p in proj:
        path = p.get("draws_path")
        if path:
            paths.setdefault(str(path), set()).add(str(p["run_id"]))
    out: dict[tuple[str, str], dict] = {}
    for path, run_ids in paths.items():
        f = ROOT / path
        if not f.exists():
            continue
        df = pl.read_parquet(f, columns=["player_id", "fpts_dk", "pass_att"])
        agg = df.group_by("player_id").agg(
            pl.col("fpts_dk").median().alias("p50_dk"),
            pl.col("pass_att").mean().alias("pass_att_mean"),
        )
        for r in agg.iter_rows(named=True):
            for rid in run_ids:
                out[(rid, r["player_id"])] = {
                    "p50_dk": r["p50_dk"], "pass_att_mean": r["pass_att_mean"]}
    return out


def graded_runs(runs: list[dict]) -> list[dict]:
    """Original forecasts only. A historical replay is not the pre-kickoff projection."""
    return [row for row in runs if not str(row.get("note") or "").startswith("replay")]


def stale_grade_rows(stored: list[dict], chosen: dict[str, str]) -> list[dict]:
    """Rows whose game is being graded from a different run. Those are not a second week."""
    stale = []
    for row in stored:
        game_id = str(row.get("game_id") or "")
        run_id = chosen.get(game_id)
        if run_id is None or str(row.get("run_id")) == str(run_id):
            continue
        stale.append(row)
    return stale


def keep_stored_draws(rows: list[dict], stored: list[dict]) -> list[dict]:
    """A rebuild with no draw file must not wipe attempts or DK p50 already graded."""
    prior = {
        (str(row["run_id"]), str(row["player_id"])): row for row in stored
    }
    out = []
    for row in rows:
        old = prior.get((str(row["run_id"]), str(row["player_id"])))
        if old is None:
            out.append(row)
            continue
        merged = dict(row)
        for key in ("proj_pass_att", "proj_dk_p50"):
            if merged.get(key) is None and old.get(key) is not None:
                merged[key] = old[key]
        out.append(merged)
    return out


def build_week(season: int, week: int, *, missing_games_only: bool = False) -> dict:
    """Write model.player_proj_actual for a fully final week. Fails closed with a reason.

    `missing_games_only` upserts games that have no rows yet and leaves the rest of the
    week alone, so a backfill cannot wipe DK p50 already stored from parquet.
    """
    missing = games_missing_result(season, week)
    if missing:
        return skip(season, week, missing_finals_reason(missing))
    actual = read_sql(
        "select player_id, fpts_dk::float8 as fpts_dk, had_opportunity "
        "from model.player_fpts_actual "
        "where season = %s and week = %s and season_type = 'REG'",
        (season, week),
    )
    if actual.is_empty():
        return skip(season, week, "scores unpublished; run score-actuals first")
    runs = read_sql(
        "select run_id::text as run_id, created_at, note from model.sim_runs "
        "where season = %s and week = %s",
        (season, week),
    )
    runs = pl.DataFrame(graded_runs(runs.to_dicts())) if not runs.is_empty() else runs
    if runs.is_empty():
        return skip(season, week, "no sim runs for the week")
    sched = read_sql(
        "select game_id, gameday, gametime, location, result from raw.schedules "
        "where season = %s and week = %s and game_type = 'REG'",
        (season, week),
    )
    run_ids = [r["run_id"] for r in runs.to_dicts()]
    cover = read_sql(
        "select distinct run_id::text as run_id, game_id from model.proj_players "
        "where run_id = any(%s::uuid[]) and position not in ('DST', 'K', 'DL', 'LB', 'DB')",
        (run_ids,),
    )
    games_by_run: dict[str, set[str]] = {}
    for row in cover.to_dicts():
        games_by_run.setdefault(str(row["run_id"]), set()).add(str(row["game_id"]))
    chosen, no_run, late = game_runs(sched.to_dicts(), runs.to_dicts(), games_by_run)
    if not chosen:
        return skip(season, week, "no projection for any final game")
    proj_df = read_sql(
        "select run_id::text as run_id, player_id, game_id, team, position, "
        "fpts_dk_mean::float8 as fpts_dk_mean, stat_summary, draws_path "
        "from model.proj_players where run_id = any(%s::uuid[]) and position not in ('DST', 'K', 'DL', 'LB', 'DB')",
        (sorted(set(chosen.values())),),
    )
    proj = [r for r in proj_df.to_dicts() if chosen.get(str(r["game_id"])) == r["run_id"]]
    weekly_df = read_sql(
        "select player_id, stats from raw.player_stats_weekly where season = %s and week = %s",
        (season, week),
    )
    weekly = {r["player_id"]: r.get("stats") or {} for r in weekly_df.to_dicts()}
    actuals = {r["player_id"]: r for r in actual.to_dicts()}
    drawstats = _draw_stats(proj)
    rows = build_rows(season, week, proj, actuals, weekly, drawstats)
    if missing_games_only:
        have = read_sql(
            "select distinct game_id from model.player_proj_actual "
            "where season = %s and week = %s",
            (season, week),
        )
        have_ids = {str(r["game_id"]) for r in have.to_dicts() if r.get("game_id")}
        rows = [r for r in rows if str(r["game_id"]) not in have_ids]
    stored = read_sql(
        "select run_id::text as run_id, player_id, game_id, "
        "proj_pass_att::float8 as proj_pass_att, proj_dk_p50::float8 as proj_dk_p50 "
        "from model.player_proj_actual where season = %s and week = %s",
        (season, week),
    )
    stored_rows = [] if stored.is_empty() else stored.to_dicts()
    rows = keep_stored_draws(rows, stored_rows)
    writing = {str(row["game_id"]) for row in rows}
    for stale in stale_grade_rows(stored_rows, {gid: rid for gid, rid in chosen.items() if gid in writing}):
        execute(
            "delete from model.player_proj_actual where run_id = %s::uuid and player_id = %s",
            (stale["run_id"], stale["player_id"]),
        )
    n = upsert(pl.DataFrame(rows, infer_schema_length=None), TABLE, KEY) if rows else 0
    return {
        "skipped": False, "reason": None, "season": season, "week": week, "n_rows": n,
        "games_without_run": no_run,
        "games_after_kickoff": late,
        "with_parquet": sum(1 for r in rows if r["proj_dk_p50"] is not None),
        "runs": sorted(set(chosen.values())),
    }


def refresh_week(season: int, week: int) -> dict:
    """Score actuals (idempotent), then build the week's table. Same path grade uses."""
    from . import actuals as A

    scored = A.persist(season)
    if scored.get("blocked"):
        return skip(season, week, "player actuals blocked: PPR does not tie out; table not written")
    return build_week(season, week)


# ----------------------------------------------------------------------------- bias cells
NOT_ENOUGH = "not enough evidence"
CANDIDATE = "candidate"


def gate(weekly_means: dict[int, float], n: int, mean: float | None,
         se: float | None) -> tuple[str, str]:
    """Consistency gate. A candidate needs n >= MIN_N, >= 2 graded weeks, the same residual
    sign in every week, and |mean residual| above one standard error."""
    if n < MIN_N:
        return NOT_ENOUGH, f"only {n} players, need {MIN_N}"
    if len(weekly_means) < 2:
        return NOT_ENOUGH, f"only {len(weekly_means)} graded week, need at least 2"
    signs = {(v > 0) - (v < 0) for v in weekly_means.values()}
    if len(signs) != 1 or 0 in signs:
        return NOT_ENOUGH, "residual sign differs between weeks"
    if mean is None or se is None or abs(mean) <= se:
        return NOT_ENOUGH, "difference is within one standard error"
    return CANDIDATE, "same sign every week, beyond one standard error"


def _se(values: list[float]) -> float | None:
    n = len(values)
    if n < 2:
        return None
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    return (var / n) ** 0.5


def _empty_cell(dimension: str, label: str) -> dict:
    return {
        "dimension": dimension, "label": label, "n": 0, "projected": None, "actual": None,
        "mean_resid": None, "mean_pct": None, "mae": None, "se": None, "weeks": {},
        "state": NOT_ENOUGH, "reason": "no players",
    }


def bias_cell(dimension: str, label: str, by_week: dict[int, list[tuple[float, float]]]) -> dict:
    """by_week: week -> [(actual, projected)]. Residual is actual - projected."""
    pairs = [p for w in by_week.values() for p in w]
    if not pairs:
        return _empty_cell(dimension, label)
    resid = [residual(a, p) for a, p in pairs]
    n = len(pairs)
    sum_proj = sum(p for _, p in pairs)
    weeks = {w: sum(residual(a, p) for a, p in v) / len(v) for w, v in by_week.items() if v}
    mean, se = sum(resid) / n, _se(resid)
    state, reason = gate(weeks, n, mean, se)
    return {
        "dimension": dimension, "label": label, "n": n,
        "projected": sum_proj / n, "actual": sum(a for a, _ in pairs) / n,
        "mean_resid": mean, "mean_pct": (100.0 * sum(resid) / sum_proj) if sum_proj else None,
        "mae": sum(abs(r) for r in resid) / n, "se": se, "weeks": weeks,
        "state": state, "reason": reason,
    }


def ratio_cell(dimension: str, label: str,
               by_week: dict[int, list[tuple[float, float, float, float]]]) -> dict:
    """Yards per touch as ratio of sums. Rows are (act_yds, act_touches, proj_yds, proj_touches).
    The SE is the ratio estimator's on the actual side; projected is a deterministic mean."""
    rows = [r for w in by_week.values() for r in w]
    sx, sy = sum(r[1] for r in rows), sum(r[0] for r in rows)
    px, py = sum(r[3] for r in rows), sum(r[2] for r in rows)
    if not rows or sx <= 0 or px <= 0:
        return _empty_cell(dimension, label)
    actual, projected = sy / sx, py / px
    n = len(rows)
    se = None
    if n > 1:
        se = ((n / (n - 1)) * sum((r[0] - actual * r[1]) ** 2 for r in rows)) ** 0.5 / sx
    weeks: dict[int, float] = {}
    for w, v in by_week.items():
        wx, wpx = sum(r[1] for r in v), sum(r[3] for r in v)
        if wx > 0 and wpx > 0:
            weeks[w] = sum(r[0] for r in v) / wx - sum(r[2] for r in v) / wpx
    mean = actual - projected
    state, reason = gate(weeks, n, mean, se)
    return {
        "dimension": dimension, "label": label, "n": n, "projected": projected,
        "actual": actual, "mean_resid": mean, "mean_pct": 100.0 * mean / projected,
        "mae": None, "se": se, "weeks": weeks, "state": state, "reason": reason,
    }


# Which existing prior channel a candidate would go through. Informational only.
OWNER_BY_DIMENSION = {
    "targets": "usage shrink (target share)",
    "carries": "usage shrink (carry share)",
    "attempts": "QB replacement baseline",
    "yards per touch": "efficiency shrink and recency weights",
}
OWNER_BY_DIMENSION["team volume"] = (
    "team run and pass volume in the game sim, not a player prior; outside shrink, recency "
    "and replacement-baseline work")
OWNER_DEFAULT = "usage shrink or recency weights; read the channel cells to see which"


def owner_for(cell: dict) -> str:
    if cell["dimension"] in OWNER_BY_DIMENSION:
        return OWNER_BY_DIMENSION[cell["dimension"]]
    if cell["label"].startswith("QB"):
        return "QB replacement baseline, then usage shrink"
    return OWNER_DEFAULT


def _active(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r.get("had_opportunity") and r.get("actual_dk") is not None
            and r.get("proj_dk_mean") is not None]


def _by_week(rows: list[dict], pair) -> dict[int, list]:
    out: dict[int, list] = {}
    for r in rows:
        v = pair(r)
        if v is not None:
            out.setdefault(int(r["week"]), []).append(v)
    return out


def _dk(r: dict):
    return (float(r["actual_dk"]), float(r["proj_dk_mean"]))


def _count(actual: str, proj: str):
    """Volume pairs. A projected player with no weekly row had zero volume, so a missing actual
    is 0; leaving them out would condition on who played and flip the sign of the bias."""
    def f(r: dict):
        a, p = r.get(actual), r.get(proj)
        if p is None:
            return None
        return (0.0 if a is None else float(a), float(p))
    return f


def _ypt(ay: str, at: str, py: str, pt: str):
    def f(r: dict):
        vals = [r.get(k) for k in (ay, at, py, pt)]
        return None if any(v is None for v in vals) else tuple(float(v) for v in vals)
    return f


COUNT_CHANNELS = (
    ("targets", ("RB", "WR", "TE"), "actual_targets", "proj_targets"),
    ("carries", ("QB", "RB"), "actual_carries", "proj_carries"),
    ("attempts", ("QB",), "actual_pass_att", "proj_pass_att"),
)
YPT_CHANNELS = (
    ("receiving yards per target", ("RB", "WR", "TE"),
     ("actual_rec_yds", "actual_targets", "proj_rec_yds", "proj_targets")),
    ("rushing yards per carry", ("QB", "RB"),
     ("actual_rush_yds", "actual_carries", "proj_rush_yds", "proj_carries")),
    ("passing yards per attempt", ("QB",),
     ("actual_pass_yds", "actual_pass_att", "proj_pass_yds", "proj_pass_att")),
)


TEAM_VOLUME = (
    ("all carries", ("QB", "RB", "WR", "TE"), "carries"),
    ("QB carries", ("QB",), "carries"),
    ("RB carries", ("RB",), "carries"),
    ("all targets", ("QB", "RB", "WR", "TE"), "targets"),
    ("RB targets", ("RB",), "targets"),
    ("WR targets", ("WR",), "targets"),
    ("TE targets", ("TE",), "targets"),
)


def team_volume_pairs(proj: list[dict], weekly: list[dict]) -> dict[str, dict[int, list]]:
    """Per team-week (actual, projected) volume. Unlike the per-player cells this is not
    conditioned on who played: projected counts every projected player (including ones who sat),
    actual counts every weekly row for the team (including players we did not project)."""
    def key(r: dict) -> tuple[int, str]:
        return int(r["week"]), str(r["team"])

    teams = {key(r) for r in proj}
    out: dict[str, dict[int, list]] = {}
    for label, positions, stat in TEAM_VOLUME:
        pcol, acol = f"proj_{stat}", stat
        proj_sum: dict[tuple[int, str], float] = {k: 0.0 for k in teams}
        act_sum: dict[tuple[int, str], float] = {k: 0.0 for k in teams}
        for r in proj:
            if r["position"] in positions and r.get(pcol) is not None:
                proj_sum[key(r)] += float(r[pcol])
        for r in weekly:
            pos = "RB" if r["position"] == "FB" else r["position"]
            k = key(r)
            if k in act_sum and pos in positions and r.get(acol) is not None:
                act_sum[k] += float(r[acol])
        by_week: dict[int, list] = {}
        for (week, team) in sorted(teams):
            by_week.setdefault(week, []).append((act_sum[(week, team)], proj_sum[(week, team)]))
        out[label] = by_week
    return out


def load_team_volume(season: int) -> dict[str, dict[int, list]]:
    proj = read_sql(
        "select week, team, position, proj_carries, proj_targets "
        "from model.player_proj_actual where season = %s",
        (season,),
    )
    if proj.is_empty():
        return {}
    weeks = sorted(proj["week"].unique().to_list())
    weekly = read_sql(
        "select week, team, position, coalesce((stats->>'carries')::float, 0) as carries, "
        "coalesce((stats->>'targets')::float, 0) as targets "
        "from raw.player_stats_weekly "
        "where season = %s and week = any(%s) and stats->>'season_type' = 'REG'",
        (season, weeks),
    )
    return team_volume_pairs(proj.to_dicts(), [] if weekly.is_empty() else weekly.to_dicts())


def report(rows: list[dict], team_volume: dict[str, dict[int, list]] | None = None) -> dict:
    """Bias cells by position, tier, position and tier, and usage channel, plus the gate."""
    active = _active(rows)
    cells: list[dict] = []
    for pos in POSITIONS:
        cells.append(bias_cell("position", pos, _by_week(
            [r for r in active if r["position"] == pos], _dk)))
    for tier in ("star", "rest"):
        cells.append(bias_cell("tier", tier, _by_week(
            [r for r in active if r["tier"] == tier], _dk)))
    for pos in POSITIONS:
        for tier in ("star", "rest"):
            cells.append(bias_cell("position and tier", f"{pos} {tier}", _by_week(
                [r for r in active if r["position"] == pos and r["tier"] == tier], _dk)))
    for dim, positions, a, p in COUNT_CHANNELS:
        for pos in positions:
            cells.append(bias_cell(dim, pos, _by_week(
                [r for r in rows if r["position"] == pos], _count(a, p))))
    for name, positions, keys in YPT_CHANNELS:
        for pos in positions:
            cells.append(ratio_cell("yards per touch", f"{pos} {name}", _by_week(
                [r for r in active if r["position"] == pos], _ypt(*keys))))
    for label, by_week in (team_volume or {}).items():
        cells.append(bias_cell("team volume", label, by_week))
    candidates = [{**c, "owner": owner_for(c)} for c in cells if c["state"] == CANDIDATE]
    return {
        "cells": cells, "candidates": candidates,
        "did_not_play": sum(1 for r in rows if not r.get("had_opportunity")),
        "n_players": len(active), "weeks": sorted({int(r["week"]) for r in rows}),
    }


# ----------------------------------------------------------------------------- report output
def load_rows(season: int) -> list[dict]:
    df = read_sql(
        "select season, week, player_id, position, tier, had_opportunity, proj_dk_mean, "
        "proj_dk_p50, actual_dk, residual_dk, proj_targets, proj_carries, proj_pass_att, "
        "proj_pass_yds, proj_rush_yds, proj_rec_yds, actual_targets, actual_carries, "
        "actual_pass_att, actual_pass_yds, actual_rush_yds, actual_rec_yds "
        "from model.player_proj_actual where season = %s",
        (season,),
    )
    return [] if df.is_empty() else df.to_dicts()


def _fmt(v: float | None, spec: str = "+.2f") -> str:
    return "\u2014" if v is None else format(v, spec)


def report_markdown(season: int, rep: dict) -> str:
    weeks = ", ".join(str(w) for w in rep["weeks"]) or "none"
    lines = [
        f"# Player projections vs actual, {season}",
        "",
        "Residual is actual minus projected DK points; positive means we underproject.",
        (f"Graded weeks: {weeks}. Players compared: {rep['n_players']}. "
         f"Projected but did not play (excluded): {rep['did_not_play']}."),
        ("Diagnostic only. A candidate is eligible for a separate, backtested prior change; "
         "nothing here changes priors."),
        ("Targets, carries and attempts count every projected player, with zero for those who sat. "
         "Team volume compares whole-team totals and also counts players we did not project. "
         "DK points and yards per touch exclude players with no opportunity."),
        (f"Gate: at least {MIN_N} players, at least 2 graded weeks, same residual sign every "
         "week, difference beyond one standard error."),
        "",
    ]
    dims = list(dict.fromkeys(c["dimension"] for c in rep["cells"]))
    for dim in dims:
        lines += [f"## {dim.capitalize()}", "",
                  "| Cell | Players | Projected | Actual | Residual | Residual % | MAE | Std error | State |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for c in (c for c in rep["cells"] if c["dimension"] == dim):
            state = c["state"] if c["state"] == CANDIDATE else f"{c['state']} ({c['reason']})"
            lines.append(
                f"| {c['label']} | {c['n']} | {_fmt(c['projected'], '.2f')} | "
                f"{_fmt(c['actual'], '.2f')} | {_fmt(c['mean_resid'])} | "
                f"{_fmt(c['mean_pct'], '+.1f')} | {_fmt(c['mae'], '.2f')} | "
                f"{_fmt(c['se'], '.2f')} | {state} |")
        lines.append("")
    lines += ["## Candidates for a prior change", ""]
    if not rep["candidates"]:
        lines.append("None. No cell passes the gate.")
    for c in rep["candidates"]:
        lines.append(f"- {c['dimension']} / {c['label']}: residual {_fmt(c['mean_resid'])} "
                     f"({c['n']} players); would go through {c['owner']}")
    return "\n".join(lines) + "\n"


def cells_rows(season: int, rep: dict) -> list[dict]:
    """One row per cell for model.player_bias. Owner is set only for gate-passing cells."""
    owners = {(c["dimension"], c["label"]): c["owner"] for c in rep["candidates"]}
    return [
        {
            "season": int(season), "ord": i, "dimension": c["dimension"], "label": c["label"],
            "n": int(c["n"]), "projected": c["projected"], "actual": c["actual"],
            "mean_resid": c["mean_resid"], "mean_pct": c["mean_pct"], "mae": c["mae"],
            "se": c["se"], "weeks_graded": len(c["weeks"]), "state": c["state"],
            "reason": c["reason"], "owner": owners.get((c["dimension"], c["label"])),
        }
        for i, c in enumerate(rep["cells"])
    ]


def persist_cells(season: int, rep: dict) -> int:
    """Replace the season's cells. Skipped when no week has been compared yet."""
    if not rep["weeks"]:
        return 0
    from ..db import replace_where

    schema = {"projected": pl.Float64, "actual": pl.Float64, "mean_resid": pl.Float64,
              "mean_pct": pl.Float64, "mae": pl.Float64, "se": pl.Float64, "owner": pl.Utf8}
    df = pl.DataFrame(cells_rows(season, rep), schema_overrides=schema, infer_schema_length=None)
    return replace_where(df, "model.player_bias", "season", int(season))


def write_report(season: int) -> tuple[str, dict]:
    rep = report(load_rows(season), load_team_volume(season))
    persist_cells(season, rep)
    path = ROOT / "output" / f"player_bias_{season}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report_markdown(season, rep))
    return str(path), rep
