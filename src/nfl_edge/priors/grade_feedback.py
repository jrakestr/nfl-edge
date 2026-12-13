"""As-of corrections from graded misses.

Week W of season S fits only rows with season < S or (season = S and week < W).
No graded rows leaves the factor at 1.

qb_ypa  actual yards per attempt over projected yards per attempt, across
        quarterbacks. Multiplies qb_pass_factor and nothing else.
total   actual game points over the kickoff-locked simulated total.
        Multiplies each team's offensive points per drive. It does not move Elo.

Shrink and clip match priors/calibration.py: weight n / (n + k), clip 0.75 to 1.25.
n is the number of quarterback rows or games that entered the sums.
A channel named in grade_feedback_off is forced back to 1.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np
import polars as pl

from ..db import read_sql
from . import calibration

NO_CHANGE = {"qb_ypa": 1.0, "total": 1.0}
CLIP = calibration.CLIP


def _shrink(raw: float | None, n: int, k: float) -> float:
    """Same-direction history. Kept so a consistent miss still uses n/(n+k)."""
    if raw is None or n <= 0:
        return 1.0
    return _factor(raw, [raw - 1.0] * n, k)


def _before(row: dict, season: int, week: int) -> bool:
    s, w = int(row["season"]), int(row["week"])
    if s < season and w == 18:
        return False
    return s < season or (s == season and w < week)


def _trust(errors: list[float], k: float) -> float:
    """How much of the miss to believe. Every miss the same way uses n/(n+k).
    A split between over and under is no trust."""
    n = len(errors)
    if n == 0:
        return 0.0
    mean = sum(errors) / n
    if mean == 0.0:
        return 0.0
    same = sum(1 for error in errors if error * mean > 0)
    n_eff = n * max(0.0, 2.0 * same / n - 1.0)
    return n_eff / (n_eff + float(k))


def _factor(raw: float | None, errors: list[float], k: float) -> float:
    if raw is None:
        return 1.0
    return min(CLIP[1], max(CLIP[0], 1.0 + _trust(errors, k) * (raw - 1.0)))


def _yard_errors(rows: list[dict]) -> list[float]:
    out = []
    for row in rows:
        py, pa = row.get("proj_pass_yds"), row.get("proj_pass_att")
        ay, aa = row.get("actual_pass_yds"), row.get("actual_pass_att")
        if None in (py, pa, ay, aa) or float(pa) <= 0 or float(aa) <= 0 or float(py) <= 0:
            continue
        out.append(float(ay) - float(py))
    return out


def _total_errors(rows: list[dict]) -> list[float]:
    out = []
    for row in rows:
        sim, actual = row.get("sim_total"), row.get("actual_total")
        if sim is None or actual is None or float(sim) <= 0:
            continue
        out.append(float(actual) - float(sim))
    return out


def _qb_ratio(rows: list[dict]) -> tuple[float | None, int]:
    proj_yds = proj_att = act_yds = act_att = 0.0
    n = 0
    for row in rows:
        py, pa = row.get("proj_pass_yds"), row.get("proj_pass_att")
        ay, aa = row.get("actual_pass_yds"), row.get("actual_pass_att")
        if py is None or pa is None or ay is None or aa is None:
            continue
        if float(pa) <= 0 or float(aa) <= 0:
            continue
        proj_yds += float(py)
        proj_att += float(pa)
        act_yds += float(ay)
        act_att += float(aa)
        n += 1
    if n == 0 or proj_att <= 0 or act_att <= 0 or proj_yds <= 0:
        return None, 0
    return (act_yds / act_att) / (proj_yds / proj_att), n


def _total_ratio(rows: list[dict]) -> tuple[float | None, int]:
    sim = actual = 0.0
    n = 0
    for row in rows:
        s, a = row.get("sim_total"), row.get("actual_total")
        if s is None or a is None or float(s) <= 0:
            continue
        sim += float(s)
        actual += float(a)
        n += 1
    if n == 0:
        return None, 0
    return actual / sim, n


def one_player_week(rows: list[dict]) -> list[dict]:
    """One stored run per player-week. A second run of the same week is not a second game.

    Rows with no `run_id` are left as given. When both stored runs carry `graded_at`,
    the later grade is the run now chosen for that week. Otherwise the first stands.
    """
    best: dict[tuple, dict] = {}
    plain: list[dict] = []
    for row in rows:
        player_id = row.get("player_id")
        if not row.get("run_id") or not player_id or row.get("season") is None or row.get("week") is None:
            plain.append(row)
            continue
        key = (int(row["season"]), int(row["week"]), str(player_id))
        prev = best.get(key)
        if prev is None:
            best[key] = row
            continue
        new_at, old_at = row.get("graded_at"), prev.get("graded_at")
        if new_at is not None and old_at is not None and new_at > old_at:
            best[key] = row
    return plain + list(best.values())


def fit(qb_rows: list[dict], total_rows: list[dict], season: int, week: int,
        k: float = 32.0, pool_k: float = 8.0) -> dict:
    """Factors from graded rows strictly before (season, week). Empty -> 1.

    The league factor is the direction of actual minus projected, weighted by how
    consistently that miss repeats. A quarterback with few graded games is pulled
    toward that league ratio before the same trust weight is applied. The total
    factor does not use the margin. Two grades of the same player-week count once.
    """
    qb_prior = one_player_week([row for row in qb_rows if _before(row, season, week)])
    total_prior = [row for row in total_rows if _before(row, season, week)]
    raw_q, _n_q = _qb_ratio(qb_prior)
    league = _factor(raw_q, _yard_errors(qb_prior), k)
    by_player: dict[str, float] = {}
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in qb_prior:
        if row.get("player_id"):
            grouped[str(row["player_id"])].append(row)
    for player_id, rows in grouped.items():
        raw, n = _qb_ratio(rows)
        if raw is None or raw_q is None:
            continue
        weight = n / (n + float(pool_k))
        pooled = raw_q + weight * (raw - raw_q)
        by_player[player_id] = _factor(pooled, _yard_errors(rows), k)
    raw_t, _n_t = _total_ratio(total_prior)
    return {
        "qb_ypa": league,
        "qb_factors": by_player,
        "total": _factor(raw_t, _total_errors(total_prior), k),
    }


def mask_off(factors: dict, off: list[str]) -> dict:
    out = dict(factors)
    for channel in off:
        if channel in out:
            out[channel] = 1.0
        if channel == "qb_ypa":
            out["qb_factors"] = {}
    return out


def apply_qb(qb: pl.DataFrame, factor: float, by_player: dict[str, float] | None = None
             ) -> pl.DataFrame:
    """Multiply qb_pass_factor. A known quarterback uses his own factor; anyone
    else uses the league factor. Attempts, shares, and raw YPA stay put."""
    if qb.is_empty() or "qb_pass_factor" not in qb.columns:
        return qb
    players = by_player or {}
    if players and "qb_id" in qb.columns:
        factors = [
            float(players.get(str(qb_id), factor))
            for qb_id in qb["qb_id"].to_list()
        ]
        if float(factor) == 1.0 and all(item == 1.0 for item in factors):
            return qb
        return qb.with_columns(
            (pl.col("qb_pass_factor") * pl.Series("grade_factor", factors)).alias("qb_pass_factor")
        )
    if float(factor) == 1.0:
        return qb
    return qb.with_columns((pl.col("qb_pass_factor") * float(factor)).alias("qb_pass_factor"))


def apply_scoring(teams: pl.DataFrame, factor: float) -> pl.DataFrame:
    """Scale offensive points per drive. Defense and pass rate stay put."""
    if teams.is_empty() or factor == 1.0 or "off_ppd" not in teams.columns:
        return teams
    return teams.with_columns((pl.col("off_ppd") * float(factor)).alias("off_ppd"))


def bootstrap_mean_ci(diffs: list[float], n_boot: int = 2000, seed: int = 2026
                      ) -> tuple[float, float, float]:
    """Mean of per-game error differences and the 95% resample interval.

    A negative difference means the channel lowered error. Games are resampled,
    not draws.
    """
    arr = np.asarray(diffs, dtype=float)
    n = int(arr.size)
    if n == 0:
        return 0.0, 0.0, 0.0
    mean = float(arr.mean())
    if n == 1:
        return mean, mean, mean
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(n_boot, n))
    means = arr[idx].mean(axis=1)
    return mean, float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))


def keep_channel(diffs: list[float], n_boot: int = 2000, seed: int = 2026) -> bool:
    """True only when the mean error fell and the 95% interval stays below zero."""
    mean, _lo, hi = bootstrap_mean_ci(diffs, n_boot=n_boot, seed=seed)
    return mean < 0.0 and hi < 0.0


def load_qb(season: int, week: int) -> list[dict]:
    """Quarterback passing rows from graded weeks before (season, week)."""
    return read_sql(
        """
        select season, week, player_id, run_id::text as run_id, graded_at,
               proj_pass_yds::float8 as proj_pass_yds,
               proj_pass_att::float8 as proj_pass_att,
               actual_pass_yds::float8 as actual_pass_yds,
               actual_pass_att::float8 as actual_pass_att
        from model.player_proj_actual
        where position = 'QB'
          and (season < %s or (season = %s and week < %s))
        """,
        (season, season, week),
    ).to_dicts()


def load_totals(season: int, week: int) -> list[dict]:
    """Kickoff-locked simulated total against the final score, weeks before the target."""
    from ..results.grade import kickoff_at, run_for_kickoff

    sched = read_sql(
        """
        select season, week, game_id, home_score::float8 as home_score,
               away_score::float8 as away_score, gameday, gametime, location
        from raw.schedules
        where game_type = 'REG'
          and home_score is not null and away_score is not null
          and (season < %s or (season = %s and week < %s))
        """,
        (season, season, week),
    )
    proj = read_sql(
        """
        select r.run_id::text as run_id, r.created_at, p.game_id,
               p.mean_total::float8 as mean_total
        from model.sim_runs r
        join model.proj_games p on p.run_id = r.run_id
        where p.mean_total is not null
        """
    )
    if sched.is_empty():
        return []
    by_game: dict[str, list[dict]] = defaultdict(list)
    if not proj.is_empty():
        for row in proj.to_dicts():
            if row.get("mean_total") is None:
                continue
            by_game[row["game_id"]].append(row)
    out = []
    for game in sched.to_dicts():
        runs = by_game.get(game["game_id"], [])
        kick = kickoff_at(game.get("gameday"), game.get("gametime"), game.get("location"))
        run_id = run_for_kickoff(runs, kick)
        chosen = next((row for row in runs if row["run_id"] == run_id), None)
        if chosen is None:
            continue
        out.append({
            "season": int(game["season"]),
            "week": int(game["week"]),
            "sim_total": float(chosen["mean_total"]),
            "actual_total": float(game["home_score"]) + float(game["away_score"]),
        })
    return out
