"""Team priors v1: pace, drives, points per drive, FG rate, pass tendencies.

Built from raw.team_game_agg only. Per team for (season, week):
  drives_mean, plays_per_drive, neutral_pass_rate, off_ppd, def_ppd_allowed, fg_per_drive,
  pass_td_share, int_rate (per pass attempt), sack_rate (per dropback), n_eff
plus a `league` dict with the unshrunk league ratios the simulator uses as its anchor.

The QB channel (qb_pass_factor) is deferred to priors-refine: passing efficiency here is whatever
the team produced over the lookback, starter-agnostic.
"""
from __future__ import annotations

from dataclasses import dataclass

import polars as pl

from ..db import read_sql
from . import common

# metric -> (numerator, denominator) columns of the team-game frame
RATIOS: dict[str, tuple[str, str]] = {
    "drives_mean": ("drives", "games"),
    "plays_per_drive": ("plays", "drives"),
    "neutral_pass_rate": ("neutral_pass_w", "plays"),
    "off_ppd": ("points", "drives"),
    "def_ppd_allowed": ("opp_points", "opp_drives"),
    "fg_per_drive": ("fg_made", "drives"),
    "pass_td_share": ("pass_td", "td"),
    "int_rate": ("interceptions", "pass_att"),
    "sack_rate": ("sacks", "dropbacks"),
}


@dataclass
class TeamPriors:
    teams: pl.DataFrame
    league: dict[str, float]


def load_team_games(season: int, week: int) -> pl.DataFrame:
    return read_sql(
        f"""
        select a.season, a.week, a.game_id, a.team, a.opponent, a.plays, a.drives, a.points,
               a.fg_made, a.td, a.pass_td, a.pass_att, a.dropbacks, a.sacks, a.interceptions,
               coalesce(a.neutral_pass_rate, a.pass_rate) as neutral_pass_rate,
               o.points as opp_points, o.drives as opp_drives
        from raw.team_game_agg a
        join raw.team_game_agg o on o.game_id = a.game_id and o.team = a.opponent
        where {common.history_where(season, week, "a")}
        """
    )


def _opponent_adjust(g: pl.DataFrame) -> pl.DataFrame:
    """One leave-one-out pass. Points fall by the opponent's other-games defensive edge,
    and points allowed fall by the opponent's other-games offensive edge.

    The edge is that rate minus the league rate, in points per drive. A team with no
    other weighted games contributes no edge. Adjusted points stay at zero or above.
    """
    needed = ("opponent", "points", "drives", "opp_points", "opp_drives", "w")
    missing = [col for col in needed if col not in g.columns]
    if missing:
        raise ValueError(f"opponent adjustment needs columns {missing}")
    totals = g.group_by("team").agg(
        (pl.col("w") * pl.col("points")).sum().alias("_off_pts"),
        (pl.col("w") * pl.col("drives")).sum().alias("_off_drv"),
        (pl.col("w") * pl.col("opp_points")).sum().alias("_def_pts"),
        (pl.col("w") * pl.col("opp_drives")).sum().alias("_def_drv"),
    )
    league = float(
        g.select((pl.col("w") * pl.col("points")).sum() / (pl.col("w") * pl.col("drives")).sum()).item()
    )
    opp = totals.rename({
        "team": "opponent",
        "_off_pts": "_o_off_pts", "_off_drv": "_o_off_drv",
        "_def_pts": "_o_def_pts", "_def_drv": "_o_def_drv",
    })
    joined = g.join(opp, on="opponent", how="left")
    loo_def_den = pl.col("_o_def_drv") - pl.col("w") * pl.col("drives")
    loo_off_den = pl.col("_o_off_drv") - pl.col("w") * pl.col("opp_drives")
    loo_def = (
        pl.when(loo_def_den > 1e-9)
        .then((pl.col("_o_def_pts") - pl.col("w") * pl.col("points")) / loo_def_den)
        .otherwise(league)
        .fill_null(league)
    )
    loo_off = (
        pl.when(loo_off_den > 1e-9)
        .then((pl.col("_o_off_pts") - pl.col("w") * pl.col("opp_points")) / loo_off_den)
        .otherwise(league)
        .fill_null(league)
    )
    return joined.with_columns(
        (pl.col("points") - (loo_def - league) * pl.col("drives")).clip(lower_bound=0.0).alias("points"),
        (pl.col("opp_points") - (loo_off - league) * pl.col("opp_drives")).clip(lower_bound=0.0).alias("opp_points"),
    ).select(g.columns)


def margin_shift(off: TeamPriors, on: TeamPriors, home: str, away: str) -> float | None:
    """Change in expected home margin, in points, from using `on` instead of `off`.

    Matches the simulator: offense plus opponent defense, times the average of the
    two teams' drive rates. League terms cancel. Missing team -> None.
    """
    def row(priors: TeamPriors, name: str) -> dict | None:
        hit = priors.teams.filter(pl.col("team") == name)
        if hit.is_empty():
            return None
        return hit.row(0, named=True)

    h0, a0, h1, a1 = row(off, home), row(off, away), row(on, home), row(on, away)
    if None in (h0, a0, h1, a1):
        return None
    d_home = (h1["off_ppd"] - h0["off_ppd"]) + (a1["def_ppd_allowed"] - a0["def_ppd_allowed"])
    d_away = (a1["off_ppd"] - a0["off_ppd"]) + (h1["def_ppd_allowed"] - h0["def_ppd_allowed"])
    drives = 0.5 * (h0["drives_mean"] + a0["drives_mean"])
    return (d_home - d_away) * drives


def build(games: pl.DataFrame, season: int, week: int, c: dict) -> TeamPriors:
    """Pure: team-game rows -> shrunk team priors. Testable without a database."""
    g = common.with_weights(games, season, week, c).with_columns(
        pl.lit(1.0).alias("games"),
        (pl.col("neutral_pass_rate") * pl.col("plays")).alias("neutral_pass_w"),
    )
    if c.get("opponent_adjust"):
        g = _opponent_adjust(g)
    league = {m: float(g.select(common.league_ratio(n, d)).item()) for m, (n, d) in RATIOS.items()}
    k = float(c["shrink_k_team"])
    per_team = g.group_by("team").agg(
        common.n_eff_kish().alias("n_eff"),
        *[common.weighted_ratio(n, d).alias(f"_{m}") for m, (n, d) in RATIOS.items()],
    )
    per_team = per_team.with_columns(
        [common.shrink(pl.col(f"_{m}"), pl.col("n_eff"), league[m], k).alias(m) for m in RATIOS]
    ).select(["team", "n_eff", *RATIOS]).sort("team")
    return TeamPriors(per_team, league)


def team_priors(season: int, week: int, c: dict | None = None) -> TeamPriors:
    c = c or common.cfg()
    return build(load_team_games(season, week), season, week, c)
