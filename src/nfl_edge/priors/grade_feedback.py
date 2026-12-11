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
    if raw is None or n <= 0:
        return 1.0
    w = n / (n + float(k))
    return min(CLIP[1], max(CLIP[0], 1.0 + w * (raw - 1.0)))


def _before(row: dict, season: int, week: int) -> bool:
    s, w = int(row["season"]), int(row["week"])
    return s < season or (s == season and w < week)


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


def fit(qb_rows: list[dict], total_rows: list[dict], season: int, week: int,
        k: float = 32.0) -> dict[str, float]:
    """Factors from graded rows strictly before (season, week). Empty -> 1."""
    raw_q, n_q = _qb_ratio([r for r in qb_rows if _before(r, season, week)])
    raw_t, n_t = _total_ratio([r for r in total_rows if _before(r, season, week)])
    return {"qb_ypa": _shrink(raw_q, n_q, k), "total": _shrink(raw_t, n_t, k)}


def mask_off(factors: dict[str, float], off: list[str]) -> dict[str, float]:
    out = dict(factors)
    for channel in off:
        if channel in out:
            out[channel] = 1.0
    return out


def apply_qb(qb: pl.DataFrame, factor: float) -> pl.DataFrame:
    """Multiply qb_pass_factor. Leaves attempts, shares, and the raw YPA columns."""
    if qb.is_empty() or factor == 1.0 or "qb_pass_factor" not in qb.columns:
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
        select season, week,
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
