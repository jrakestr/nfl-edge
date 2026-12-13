"""Paired replay: the same seed, with and without graded misses.

Does not write a sim run. A note is never stored, so a replay cannot become the
graded forecast. Week W reads only earlier weeks. A channel is ready for the
live config only when its game-resampled error interval stays below zero.
"""
from __future__ import annotations

import json
import shutil
from copy import deepcopy

import polars as pl

from ..config import load_yaml
from ..db import read_sql
from ..priors import grade_feedback
from ..sim import slate

METRICS = ("margin", "total", "qb", "fpts")
CHANNEL_METRIC = {"elo": "margin", "qb_ypa": "qb", "total": "total"}
DRAW_INVARIANTS = ("td_sum", "qb_totals")


def variants(base: dict | None = None) -> list[tuple[str, dict]]:
    """Baseline, each correction alone, then all of them. Elo applies stored ratings."""
    src = dict(load_yaml("sim.yaml")["priors"] if base is None else base)
    def one(**over: object) -> dict:
        cfg = deepcopy(src)
        cfg.update(over)
        return cfg
    off = ["qb_ypa", "total"]
    return [
        ("baseline", one(elo_k=0, grade_feedback=True, grade_feedback_off=list(off))),
        ("elo", one(elo_k=0.03, grade_feedback=True, grade_feedback_off=list(off))),
        ("qb_ypa", one(elo_k=0, grade_feedback=True, grade_feedback_off=["total"])),
        ("total", one(elo_k=0, grade_feedback=True, grade_feedback_off=["qb_ypa"])),
        ("combined", one(elo_k=0.03, grade_feedback=True, grade_feedback_off=[])),
    ]


def _mean(summary: object, key: str) -> float | None:
    if isinstance(summary, str):
        summary = json.loads(summary)
    block = (summary or {}).get(key) if isinstance(summary, dict) else None
    if not isinstance(block, dict) or block.get("mean") is None:
        return None
    return float(block["mean"])


def failed_draw_invariants(checks: pl.DataFrame) -> list[str]:
    """Games whose touchdown or quarterback-yard totals broke on a draw."""
    if checks.is_empty():
        return ["no draw checks"]
    bad = checks.filter(
        (pl.col("severity") == "invariant")
        & pl.col("check_name").is_in(list(DRAW_INVARIANTS))
        & (~pl.col("passed"))
    )
    return [f"{row['game_id']} {row['check_name']}" for row in bad.to_dicts()]


def score_week(proj_games: pl.DataFrame, proj_players: pl.DataFrame,
               actual_games: pl.DataFrame, actual_players: pl.DataFrame) -> list[dict]:
    """Absolute error per game. A game with no final score is left out, not zeroed."""
    games = {row["game_id"]: row for row in actual_games.to_dicts()}
    players: dict[str, dict] = {}
    if not actual_players.is_empty():
        for row in actual_players.to_dicts():
            players[row["player_id"]] = row
    by_game: dict[str, list[dict]] = {}
    if not proj_players.is_empty():
        for row in proj_players.to_dicts():
            by_game.setdefault(row["game_id"], []).append(row)
    out = []
    for game in proj_games.to_dicts():
        actual = games.get(game["game_id"])
        if actual is None or actual.get("margin") is None or actual.get("total") is None:
            continue
        qb_err = _qb_error(by_game.get(game["game_id"], []), players)
        fpts_err = _fpts_error(by_game.get(game["game_id"], []), players)
        out.append({
            "game_id": game["game_id"],
            "margin_err": abs(float(game["mean_spread"]) - float(actual["margin"])),
            "total_err": abs(float(game["mean_total"]) - float(actual["total"])),
            "qb_err": qb_err,
            "fpts_err": fpts_err,
        })
    return out


def _qb_error(projected: list[dict], actual_players: dict[str, dict]) -> float | None:
    """Mean absolute pass-yard error of each team's most-used passer.

    A backup with fewer attempts does not replace his starter, and the other
    team's starter is not dropped because he threw less.
    """
    by_team: dict[str, tuple[float, float]] = {}
    for row in projected:
        if row.get("position") != "QB":
            continue
        actual = actual_players.get(row["player_id"])
        if actual is None or actual.get("pass_att") is None or float(actual["pass_att"]) <= 0:
            continue
        if actual.get("pass_yds") is None:
            continue
        proj = _mean(row.get("stat_summary"), "pass_yds")
        if proj is None:
            continue
        att = float(actual["pass_att"])
        team = str(row.get("team") or row["player_id"])
        prev = by_team.get(team)
        if prev is None or att > prev[0]:
            by_team[team] = (att, abs(proj - float(actual["pass_yds"])))
    if not by_team:
        return None
    errs = [err for _, err in by_team.values()]
    return sum(errs) / len(errs)


def _fpts_error(projected: list[dict], actual_players: dict[str, dict]) -> float | None:
    errs = []
    for row in projected:
        if row.get("position") not in ("QB", "RB", "WR", "TE"):
            continue
        actual = actual_players.get(row["player_id"])
        if actual is None or actual.get("fpts_ppr") is None:
            continue
        proj = _mean(row.get("stat_summary"), "fpts_ppr")
        if proj is None:
            continue
        errs.append(abs(proj - float(actual["fpts_ppr"])))
    if not errs:
        return None
    return sum(errs) / len(errs)


def _mae(rows: list[dict], key: str) -> tuple[int, float | None]:
    vals = [float(row[key]) for row in rows if row.get(key) is not None]
    if not vals:
        return 0, None
    return len(vals), sum(vals) / len(vals)


def compare_errors(baseline: list[dict], learned: list[dict]) -> dict:
    """Learned minus baseline. Negative means the learned forecast was closer."""
    base = {row["game_id"]: row for row in baseline}
    paired: dict[str, list[float]] = {metric: [] for metric in METRICS}
    mae_b: dict[str, list[float]] = {metric: [] for metric in METRICS}
    mae_l: dict[str, list[float]] = {metric: [] for metric in METRICS}
    n = 0
    for row in learned:
        prev = base.get(row["game_id"])
        if prev is None:
            continue
        n += 1
        for metric in METRICS:
            key = f"{metric}_err"
            if prev.get(key) is None or row.get(key) is None:
                continue
            mae_b[metric].append(float(prev[key]))
            mae_l[metric].append(float(row[key]))
            paired[metric].append(float(row[key]) - float(prev[key]))
    report: dict = {"n_games": n}
    for metric in METRICS:
        mean, lo, hi = grade_feedback.bootstrap_mean_ci(paired[metric])
        report[metric] = {
            "n": len(paired[metric]),
            "baseline_mae": None if not mae_b[metric] else sum(mae_b[metric]) / len(mae_b[metric]),
            "learned_mae": None if not mae_l[metric] else sum(mae_l[metric]) / len(mae_l[metric]),
            "change": mean if paired[metric] else None,
            "lo": lo if paired[metric] else None,
            "hi": hi if paired[metric] else None,
            "keep": grade_feedback.keep_channel(paired[metric]) if paired[metric] else False,
        }
    return report


def load_actuals(season: int, week: int) -> tuple[pl.DataFrame, pl.DataFrame]:
    games = read_sql(
        """
        select game_id, home_team, away_team,
               result::float8 as margin, total::float8 as total
        from raw.schedules
        where season = %s and week = %s and game_type = 'REG'
        """,
        (season, week),
    )
    players = read_sql(
        """
        select player_id, team, position,
               (stats->>'passing_yards')::float8 as pass_yds,
               (stats->>'attempts')::float8 as pass_att,
               (stats->>'fantasy_points_ppr')::float8 as fpts_ppr
        from raw.player_stats_weekly
        where season = %s and week = %s
        """,
        (season, week),
    )
    return games, players


def _run_variant(season: int, week: int, cfg: dict, draws: int, seed: int) -> slate.RunResult:
    from .. import priors as pr

    priors = pr.build(season, week, cfg)
    result = slate.run(season, week, draws=draws, seed=seed, persist=False, priors=priors)
    path = slate.DRAWS_ROOT / str(season) / str(week) / result.run_id
    shutil.rmtree(path, ignore_errors=True)
    return result


def priors_match(season: int, week: int) -> bool:
    """True when every correction leaves the prior object the baseline already had."""
    from .. import priors as pr

    named = dict(variants())
    base = pr.build(season, week, named["baseline"])
    other = pr.build(season, week, named["combined"])
    if base.elo != other.elo:
        return False
    if abs(float(base.calibration.get("qb_ypa", 1)) - float(other.calibration.get("qb_ypa", 1))) > 1e-9:
        return False
    if abs(float(base.calibration.get("total", 1)) - float(other.calibration.get("total", 1))) > 1e-9:
        return False
    return (base.calibration.get("qb_factors") or {}) == (other.calibration.get("qb_factors") or {})


def replay_week(season: int, week: int, draws: int = 2000, seed: int = 2026,
                names: list[str] | None = None) -> dict:
    """Simulate one week under each requested correction. Stops if a draw invariant fails."""
    actual_games, actual_players = load_actuals(season, week)
    if actual_games.is_empty():
        raise RuntimeError(f"no regular-season games for {season} week {week}")
    scored = actual_games.filter(pl.col("margin").is_not_null())
    if scored.is_empty():
        raise RuntimeError(f"{season} week {week} has no final scores")
    chosen = dict(variants())
    wanted = names or list(chosen)
    scores: dict[str, list[dict]] = {}
    for name in wanted:
        result = _run_variant(season, week, chosen[name], draws, seed)
        broken = failed_draw_invariants(result.checks)
        if broken:
            raise RuntimeError(f"{season} week {week} {name} broke draw totals: {broken[:8]}")
        scores[name] = score_week(result.proj_games, result.proj_players, actual_games, actual_players)
    report = {"season": season, "week": week, "draws": draws, "seed": seed, "variants": {}}
    base_rows = scores["baseline"]
    for name, rows in scores.items():
        n_margin, mae = _mae(rows, "margin_err")
        block = compare_errors(base_rows, rows) if name != "baseline" else {"n_games": len(rows)}
        if name == "baseline":
            for metric in METRICS:
                count, value = _mae(rows, f"{metric}_err")
                block[metric] = {"n": count, "baseline_mae": value, "learned_mae": value, "change": 0.0,
                                 "lo": 0.0, "hi": 0.0, "keep": False}
        block["margin_n"] = n_margin
        block["margin_mae"] = mae
        report["variants"][name] = block
    return report


def _same_priors(base, other) -> bool:
    if base.elo != other.elo:
        return False
    if abs(float(base.calibration.get("qb_ypa", 1)) - float(other.calibration.get("qb_ypa", 1))) > 1e-9:
        return False
    if abs(float(base.calibration.get("total", 1)) - float(other.calibration.get("total", 1))) > 1e-9:
        return False
    return (base.calibration.get("qb_factors") or {}) == (other.calibration.get("qb_factors") or {})


def replay_range(weeks: list[tuple[int, int]], draws: int = 2000, seed: int = 2026) -> dict:
    """Score every listed week. Identical corrections are not simulated five times.

    The resample interval is over games, pooled across weeks. A week whose
    learned prior matches the baseline is counted, and its error change is zero.
    """
    import json
    import sys

    from .. import db
    from .. import priors as pr

    original = db.read_sql
    cache: dict[str, pl.DataFrame] = {}

    def cached(sql, params=None):
        key = sql + "\n" + json.dumps(params, default=str, sort_keys=True)
        hit = cache.get(key)
        if hit is None:
            hit = original(sql, params)
            cache[key] = hit
        return hit

    patched = []
    for mod in list(sys.modules.values()):
        if getattr(mod, "read_sql", None) is original:
            mod.read_sql = cached
            patched.append(mod)
    scores: dict[str, list[dict]] = {name: [] for name, _ in variants()}
    identical: list[str] = []
    simulated: list[str] = []
    try:
        named = dict(variants())
        for season, week in weeks:
            cache.clear()
            base_prior = pr.build(season, week, named["baseline"])
            combined_prior = pr.build(season, week, named["combined"])
            same = _same_priors(base_prior, combined_prior)
            label = f"{season}-w{week}"
            if same:
                identical.append(label)
                result = _run_built(season, week, base_prior, draws, seed)
                rows = score_week(*result, *load_actuals(season, week))
                for bucket in scores.values():
                    bucket.extend(rows)
                continue
            simulated.append(label)
            built = {"baseline": base_prior, "combined": combined_prior}
            for name in ("elo", "qb_ypa", "total"):
                built[name] = pr.build(season, week, named[name])
            for name, prior in built.items():
                result = _run_built(season, week, prior, draws, seed)
                scores[name].extend(score_week(*result, *load_actuals(season, week)))
    finally:
        for mod in patched:
            mod.read_sql = original
    report = {
        "draws": draws,
        "seed": seed,
        "identical_weeks": identical,
        "simulated_weeks": simulated,
        "variants": {},
    }
    for name, rows in scores.items():
        block = compare_errors(scores["baseline"], rows)
        report["variants"][name] = block
    return report


def _run_built(season: int, week: int, priors, draws: int, seed: int):
    result = slate.run(season, week, draws=draws, seed=seed, persist=False, priors=priors)
    broken = failed_draw_invariants(result.checks)
    if broken:
        raise RuntimeError(f"{season} week {week} broke draw totals: {broken[:8]}")
    path = slate.DRAWS_ROOT / str(season) / str(week) / result.run_id
    shutil.rmtree(path, ignore_errors=True)
    return result.proj_games, result.proj_players


def preview_week(season: int, week: int, draws: int = 2000, seed: int = 2026) -> dict:
    """Unplayed slate: what the learned forecast changes. Nothing is written."""
    named = dict(variants())
    base = _run_variant(season, week, named["baseline"], draws, seed)
    learned = _run_variant(season, week, named["combined"], draws, seed)
    for label, result in (("baseline", base), ("combined", learned)):
        broken = failed_draw_invariants(result.checks)
        if broken:
            raise RuntimeError(f"{season} week {week} {label} broke draw totals: {broken[:8]}")
    b_games = {row["game_id"]: row for row in base.proj_games.to_dicts()}
    games = []
    for row in learned.proj_games.to_dicts():
        prev = b_games[row["game_id"]]
        games.append({
            "game_id": row["game_id"],
            "margin_base": float(prev["mean_spread"]),
            "margin_learned": float(row["mean_spread"]),
            "margin_change": float(row["mean_spread"]) - float(prev["mean_spread"]),
            "total_base": float(prev["mean_total"]),
            "total_learned": float(row["mean_total"]),
            "total_change": float(row["mean_total"]) - float(prev["mean_total"]),
        })
    b_players = {row["player_id"]: row for row in base.proj_players.to_dicts()}
    qbs = []
    for row in learned.proj_players.to_dicts():
        if row.get("position") != "QB":
            continue
        prev = b_players.get(row["player_id"])
        if prev is None:
            continue
        new = _mean(row.get("stat_summary"), "pass_yds")
        old = _mean(prev.get("stat_summary"), "pass_yds")
        if new is None or old is None:
            continue
        qbs.append({
            "player_id": row["player_id"],
            "team": row.get("team"),
            "yards_base": old,
            "yards_learned": new,
            "yards_change": new - old,
        })
    return {"season": season, "week": week, "games": games, "qbs": qbs}
