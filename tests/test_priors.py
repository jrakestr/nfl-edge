"""Priors v1: shrinkage moves toward the league mean with fewer games; leakage filter; weights.

Uses the pure builders (team.build, common.*) on synthetic team-game rows; no database.
The overrides test lands with priors-refine.
"""
import inspect

import polars as pl
import pytest

from nfl_edge.priors import common, efficiency, qb, team, usage

CFG = {"recency_half_life_weeks": 8, "shrink_k_team": 4}

# a league of two "average" teams plus one hot team; per-game columns team.build needs
COLS = ["season", "week", "team", "plays", "drives", "points", "fg_made", "td", "pass_td", "pass_att",
        "dropbacks", "sacks", "interceptions", "neutral_pass_rate", "opp_points", "opp_drives"]


def _game(season, week, tm, points=24, drives=11, opp_points=24):
    return (season, week, tm, 63, drives, points, 2, 2, 1, 35, 37, 2, 1, 0.58, opp_points, drives)


def _frame(hot_weeks: int, hot_points: int = 40) -> pl.DataFrame:
    rows = []
    for w in range(1, 9):
        rows.append(_game(2025, w, "AVG1"))
        rows.append(_game(2025, w, "AVG2"))
    for w in range(1, hot_weeks + 1):
        rows.append(_game(2025, w, "HOT", points=hot_points))
    return pl.DataFrame(rows, orient="row", schema=COLS)


def _ppd(games: pl.DataFrame, tm: str, week: int = 9) -> tuple[float, float]:
    p = team.build(games, 2025, week, CFG)
    row = p.teams.filter(pl.col("team") == tm).row(0, named=True)
    return row["off_ppd"], p.league["off_ppd"]


def test_fewer_games_shrinks_closer_to_league():
    raw_hot = 40 / 11
    dists = []
    for n in (1, 3, 8):
        ppd, league = _ppd(_frame(n), "HOT")
        assert league < ppd < raw_hot            # between league mean and raw rate
        dists.append(raw_hot - ppd)
    assert dists[0] > dists[1] > dists[2]        # more games -> less shrinkage


def test_team_at_league_mean_is_unchanged_by_shrinkage():
    ppd, league = _ppd(_frame(0), "AVG1")       # league of identical teams
    assert ppd == pytest.approx(league, abs=1e-9)
    assert league == pytest.approx(24 / 11)


def test_shrink_weight_formula():
    df = pl.DataFrame({"v": [1.0, 1.0, float("nan"), None], "n": [4.0, 0.0, 4.0, 4.0]})
    out = df.select(common.shrink(pl.col("v"), pl.col("n"), 0.0, 4.0).alias("s"))["s"].to_list()
    assert out[0] == pytest.approx(0.5)          # n == k -> halfway
    assert out[1] == pytest.approx(0.0)          # no data -> target
    assert out[2] == pytest.approx(0.0)          # 0/0 -> target
    assert out[3] == pytest.approx(0.0)


def test_recency_weights_and_prior_season():
    df = pl.DataFrame({"season": [2025, 2025, 2024], "week": [8, 1, 17]})
    w = common.with_weights(df, 2025, 9, CFG)["w"].to_list()
    h = CFG["recency_half_life_weeks"]
    assert w[0] == pytest.approx(2 ** (-1 / h))   # age = 1
    assert w[1] == pytest.approx(2 ** (-8 / h))   # age = 8
    assert w[2] == pytest.approx(2 ** (-10 / h))  # age = 18 + (9 - 17)
    assert w[0] > w[1] > w[2]


def test_history_filter_excludes_target_week_and_future():
    where = common.history_where(2025, 9, "a")
    assert where == (
        "((a.season >= 2022 and a.season < 2025 and a.week <> 18) "
        "or (a.season = 2025 and a.week < 9))"
    )
    df = pl.DataFrame({
        "season": [2021, 2022, 2022, 2023, 2023, 2024, 2024, 2025, 2025, 2025, 2026],
        "week":   [1,    17,   18,   17,   18,   17,   18,   8,    9,    10,   1],
    })
    kept = common.drop_prior_week18(df, 2025).filter(
        ((pl.col("season") >= 2022) & (pl.col("season") < 2025))
        | ((pl.col("season") == 2025) & (pl.col("week") < 9))
    )
    assert kept.select(["season", "week"]).rows() == [(2022, 17), (2023, 17), (2024, 17), (2025, 8)]


def test_three_season_window_and_weights_drop_leakage_rows():
    """New window + with_weights + SQL-shaped filter: S,W / future / wk18 / S-4 out; S-3,17 and S,W-1 in."""
    s, w = 2025, 9
    where = common.history_where(s, w)
    assert where == (
        f"((season >= {s - 3} and season < {s} and week <> 18) "
        f"or (season = {s} and week < {w}))"
    )
    # ffopportunity week W uses the same hist filter — it cannot enter week W priors
    body = inspect.getsource(usage.load_player_weeks)
    assert "from raw.ff_opportunity_weekly where {hist}" in body
    assert "hist = common.history_where(season, week)" in body

    df = pl.DataFrame({
        "season": [s, s, s, s + 1, s - 1, s - 2, s - 3, s - 3, s - 4],
        "week":   [w, w + 1, w - 1, 1, 18, 18, 18, 17, 1],
        "src":    ["target", "future", "ok_cur", "future_szn", "wk18_s1", "wk18_s2",
                   "wk18_s3", "ok_s3", "s4"],
    })
    sql_shaped = df.filter(
        ((pl.col("season") >= s - 3) & (pl.col("season") < s) & (pl.col("week") != 18))
        | ((pl.col("season") == s) & (pl.col("week") < w))
    )
    kept = common.with_weights(sql_shaped, s, w, CFG)
    pairs = set(kept.select(["season", "week"]).rows())
    assert (s, w) not in pairs
    assert (s, w + 1) not in pairs
    assert (s - 1, 18) not in pairs
    assert (s - 2, 18) not in pairs
    assert (s - 3, 18) not in pairs
    assert (s - 4, 1) not in pairs
    assert (s - 3, 17) in pairs
    assert (s, w - 1) in pairs


def test_history_filter_excludes_prior_season_week_18():
    where = common.history_where(2026, 1)
    assert where == (
        "((season >= 2023 and season < 2026 and week <> 18) "
        "or (season = 2026 and week < 1))"
    )
    df = pl.DataFrame({
        "season": [2022, 2023, 2023, 2024, 2024, 2025, 2025, 2025, 2026],
        "week":   [1,    17,   18,   17,   18,   17,   18,   1,    1],
    })
    kept = common.drop_prior_week18(df, 2026)
    assert kept.select(["season", "week"]).rows() == [
        (2022, 1), (2023, 17), (2024, 17), (2025, 17), (2025, 1), (2026, 1),
    ]
    assert kept.filter(pl.col("season") == 2025)["week"].to_list() == [17, 1]
    # team builder must not let a prior-season week-18 blowout into n_eff or the rate
    rows = [_game(2025, w, "AVG1") for w in range(1, 9)]
    rows += [_game(2025, w, "AVG2") for w in range(1, 9)]
    rows += [_game(2024, w, "HOT", points=24) for w in range(1, 18)]
    rows.append(_game(2024, 18, "HOT", points=80))
    p = team.build(pl.DataFrame(rows, orient="row", schema=COLS), 2025, 9, CFG)
    hot = p.teams.filter(pl.col("team") == "HOT").row(0, named=True)
    g = common.with_weights(
        common.drop_prior_week18(pl.DataFrame(rows, orient="row", schema=COLS), 2025)
        .filter(pl.col("team") == "HOT"),
        2025, 9, CFG,
    )
    w = g["w"]
    kish = float(w.sum() ** 2 / (w ** 2).sum())
    assert hot["n_eff"] == pytest.approx(kish)
    assert 18 not in common.with_weights(
        pl.DataFrame(rows, orient="row", schema=COLS), 2025, 9, CFG
    ).filter(pl.col("team") == "HOT")["week"].to_list()


def test_league_anchor_is_unshrunk_pooled_ratio():
    g = _frame(8)
    p = team.build(g, 2025, 9, CFG)
    assert p.league["off_ppd"] == pytest.approx((24 * 16 + 40 * 8) / (11 * 24))


# ---------------------------------------------------------------- priors-refine: usage overrides,
# depth-chart cold start, QB channel

UCFG = {**CFG, "shrink_k_usage": 3, "cold_start_frac": 0.6,
        "cold_start_rank_factor": {1: 1.0, 2: 0.6, 3: 0.35, 4: 0.20, 5: 0.12},
        "shrink_k_qb_att": 150, "qb_factor_clip": [0.8, 1.2], "qb_att_share_prior": 0.97, "shrink_k_qb_share": 3}
PW_COLS = ["season", "week", "player_id", "team", "position", "targets", "carries", "attempts",
           "team_targets", "team_carries", "rec_td_exp", "rush_td_exp", "team_rec_td_exp",
           "team_rush_td_exp", "offense_pct"]


def _pw():
    rows = []
    for w in range(1, 9):
        # team T: qb, two WR, one RB; team targets 30, carries 25
        rows += [
            (2025, w, "qb", "T", "QB", 0, 3, 30, 30, 25, 0.0, 0.1, 1.0, 1.0, 1.0),
            (2025, w, "wr1", "T", "WR", 18, 0, 0, 30, 25, 0.6, 0.0, 1.0, 1.0, 0.9),
            (2025, w, "wr2", "T", "WR", 12, 0, 0, 30, 25, 0.4, 0.0, 1.0, 1.0, 0.8),
            (2025, w, "rb1", "T", "RB", 0, 22, 0, 30, 25, 0.0, 0.9, 1.0, 1.0, 0.7),
        ]
    return pl.DataFrame(rows, orient="row", schema=PW_COLS)


def _roster(extra=()):
    base = [("T", "qb", "QB", "QB One"), ("T", "wr1", "WR", "WR One"), ("T", "wr2", "WR", "WR Two"),
            ("T", "rb1", "RB", "RB One"), *extra]
    return pl.DataFrame(base, orient="row", schema=["team", "player_id", "position", "full_name"])


def test_override_out_zeroes_player_and_renormalizes():
    ov = pl.DataFrame({"player_id": ["wr1"], "status": ["out"], "usage_multiplier": [1.0]})
    u = usage.build(_pw(), _roster(), 2025, 9, UCFG, overrides=ov)
    assert u.filter(pl.col("player_id") == "wr1")["target_share"][0] == 0.0
    assert u.filter(pl.col("player_id") == "wr2")["target_share"][0] == pytest.approx(1.0)
    assert u["target_share"].sum() == pytest.approx(1.0)


def test_override_multiplier_scales_before_renorm():
    base = usage.build(_pw(), _roster(), 2025, 9, UCFG)
    ov = pl.DataFrame({"player_id": ["wr2"], "status": ["active"], "usage_multiplier": [1.5]})
    u = usage.build(_pw(), _roster(), 2025, 9, UCFG, overrides=ov)
    b1 = base.filter(pl.col("player_id") == "wr2")["target_share"][0]
    b2 = u.filter(pl.col("player_id") == "wr2")["target_share"][0]
    assert b2 > b1 and u["target_share"].sum() == pytest.approx(1.0)


def test_depth_chart_cold_start_adds_rostered_player_without_history():
    depth = pl.DataFrame({"player_id": ["wr3", "wr1", "wr2"], "depth_rank": [3, 1, 2]})
    u = usage.build(_pw(), _roster(extra=[("T", "wr3", "WR", "WR Three")]), 2025, 9, UCFG, depth=depth)
    wr3 = u.filter(pl.col("player_id") == "wr3")
    assert wr3.height == 1 and 0 < wr3["target_share"][0] < u.filter(pl.col("player_id") == "wr2")["target_share"][0]
    assert u["target_share"].sum() == pytest.approx(1.0)
    # without a depth chart the same player is excluded
    assert usage.build(_pw(), _roster(extra=[("T", "wr3", "WR", "WR Three")]), 2025, 9, UCFG) \
        .filter(pl.col("player_id") == "wr3").is_empty()


def test_depth_chart_cold_start_includes_ranks_4_and_5():
    depth = pl.DataFrame({
        "player_id": ["wr3", "wr4", "wr5", "wr6"],
        "depth_rank": [3, 4, 5, 6],
    })
    extra = [
        ("T", "wr3", "WR", "WR Three"),
        ("T", "wr4", "WR", "WR Four"),
        ("T", "wr5", "WR", "WR Five"),
        ("T", "wr6", "WR", "WR Six"),
    ]
    u = usage.build(_pw(), _roster(extra=extra), 2025, 9, UCFG, depth=depth)
    wr3 = u.filter(pl.col("player_id") == "wr3")["target_share"][0]
    wr4 = u.filter(pl.col("player_id") == "wr4")["target_share"][0]
    wr5 = u.filter(pl.col("player_id") == "wr5")["target_share"][0]
    assert u.filter(pl.col("player_id") == "wr4").height == 1
    assert u.filter(pl.col("player_id") == "wr5").height == 1
    assert u.filter(pl.col("player_id") == "wr6").is_empty()
    assert 0 < wr5 < wr4 < wr3
    assert u["target_share"].sum() == pytest.approx(1.0)


def test_announced_starter_beats_attempts_for_qb1():
    ros = _roster(extra=[("T", "qb2", "QB", "QB Two"), ("T", "qb3", "QB", "QB Three")])
    pw = pl.concat([_pw(), pl.DataFrame(
        [(2025, 1, "qb2", "T", "QB", 0, 2, 10, 30, 25, 0.0, 0.1, 1.0, 1.0, 0.2),
         (2025, 1, "qb3", "T", "QB", 0, 5, 2, 30, 25, 0.0, 0.2, 1.0, 1.0, 0.2)],
        orient="row", schema=PW_COLS,
    )])
    u = usage.build(pw, ros, 2025, 9, UCFG)                       # no starters -> most attempts
    assert u.filter(pl.col("is_qb1"))["player_id"].to_list() == ["qb"]
    # QB3 is neither QB1 nor QB2, so his carry_share and rz_carry_share are zeroed
    qb3 = u.filter(pl.col("player_id") == "qb3").row(0, named=True)
    assert qb3["carry_share"] == 0.0 and qb3["rz_carry_share"] == 0.0
    depth = pl.DataFrame({"player_id": ["qb2"], "depth_rank": [1]})
    st = pl.DataFrame({"team": ["T"], "qb_id": ["qb2"]})
    u = usage.build(_pw(), ros, 2025, 9, UCFG, starters=st, depth=depth)
    assert u.filter(pl.col("is_qb1"))["player_id"].to_list() == ["qb2"]
    assert u.filter(pl.col("is_qb2"))["player_id"].to_list() == ["qb"]
    ov = pl.DataFrame({"player_id": ["qb2"], "status": ["out"], "usage_multiplier": [1.0]})
    u = usage.build(_pw(), ros, 2025, 9, UCFG, starters=st, overrides=ov)
    assert u.filter(pl.col("is_qb1"))["player_id"].to_list() == ["qb"]   # out starter falls back


def _qb_weeks(ypa_starter=8.0, ypa_league=7.0):
    rows = []
    for w in range(1, 9):
        rows.append((2025, w, "star", "T", 30.0, 30 * ypa_starter, 31.0, 30 * ypa_starter + 7.0))
        rows.append((2025, w, "mop", "T", 1.0, 7.0, 31.0, 30 * ypa_starter + 7.0))
        rows.append((2025, w, "avg", "U", 30.0, 30 * ypa_league, 30.0, 30 * ypa_league))
    return pl.DataFrame(rows, orient="row", schema=["season", "week", "player_id", "team", "attempts",
                                                    "pass_yds", "team_attempts", "team_pass_yds"])


def test_qb_factor_is_one_for_the_qb_who_produced_the_lookback_and_below_one_for_a_backup():
    st = pl.DataFrame({"team": ["T"], "qb_id": ["star"]})
    fb = pl.DataFrame({"team": ["T"], "player_id": ["star"]})
    q = qb.build(_qb_weeks(), st, fb, 2025, 9, UCFG).row(0, named=True)
    assert q["qb_pass_factor"] == pytest.approx(1.0, abs=0.02)
    assert q["qb_att_share"] == pytest.approx(1.0)  # expected starter takes the full share
    assert q["qb_lookback_id"] == "star"
    assert q["n_att"] == pytest.approx(240.0)
    assert q["qb_lookback_att"] == pytest.approx(240.0)
    backup = pl.DataFrame({"team": ["T"], "qb_id": ["newguy"]})     # no history -> factor 1.0
    q2 = qb.build(_qb_weeks(), backup, fb, 2025, 9, UCFG).row(0, named=True)
    assert q2["n_att"] == pytest.approx(0.0)
    assert q2["qb_pass_factor"] == pytest.approx(1.0)  # no information, no adjustment
    assert q2["qb_att_share"] == pytest.approx(1.0)  # full share even with no history
    assert q2["qb_id"] == "newguy"
    assert q2["qb_lookback_id"] == "star"
    assert q2["qb_lookback_att"] == pytest.approx(240.0)


def test_qb_share_keeps_shrunk_value_when_starter_override_dampens():
    st = pl.DataFrame({"team": ["T"], "qb_id": ["star"]})
    fb = pl.DataFrame({"team": ["T"], "player_id": ["star"]})
    ov = pl.DataFrame({"player_id": ["star"], "status": ["questionable"],
                       "usage_multiplier": [0.5]})
    q = qb.build(_qb_weeks(), st, fb, 2025, 9, UCFG, overrides=ov).row(0, named=True)
    assert q["qb_att_share"] < 1.0  # dampened starter keeps the shrunk share
    ov_out = pl.DataFrame({"player_id": ["star"], "status": ["out"],
                           "usage_multiplier": [1.0]})
    q2 = qb.build(_qb_weeks(), st, fb, 2025, 9, UCFG, overrides=ov_out).row(0, named=True)
    assert q2["qb_att_share"] == pytest.approx(1.0)


def test_small_sample_backup_on_a_weak_passing_team_is_not_an_upgrade():
    # Lookback QB below league YPA; the backup's 8 attempts carry almost no information, so his
    # YPA shrinks toward the incumbent's team YPA (model.md), not the league: factor ~1, never a boost.
    st = pl.DataFrame({"team": ["T"], "qb_id": ["mop"]})
    fb = pl.DataFrame({"team": ["T"], "player_id": ["star"]})
    q = qb.build(_qb_weeks(ypa_starter=6.0, ypa_league=8.0), st, fb, 2025, 9, UCFG).row(0, named=True)
    assert q["qb_id"] == "mop"
    assert q["qb_pass_factor"] <= 1.02


def test_ruled_out_announced_starter_is_replaced_by_the_fallback_qb():
    # raw.schedules still names the injured starter; the team's QB channel must price the QB who plays.
    st = pl.DataFrame({"team": ["T"], "qb_id": ["star"]})
    fb = pl.DataFrame({"team": ["T"], "player_id": ["mop"]})
    for status in ("out", "doubtful", "ir", "OUT"):
        ov = pl.DataFrame({"player_id": ["star"], "status": [status], "usage_multiplier": [0.0]})
        q = qb.build(_qb_weeks(), st, fb, 2025, 9, UCFG, overrides=ov).row(0, named=True)
        assert q["qb_id"] == "mop", status
    ov_q = pl.DataFrame({"player_id": ["star"], "status": ["questionable"], "usage_multiplier": [1.0]})
    assert qb.build(_qb_weeks(), st, fb, 2025, 9, UCFG, overrides=ov_q)["qb_id"].to_list() == ["star"]


def test_qb_starter_falls_back_when_schedule_has_none():
    st = pl.DataFrame(schema={"team": pl.Utf8, "qb_id": pl.Utf8})
    fb = pl.DataFrame({"team": ["T"], "player_id": ["star"]})
    assert qb.build(_qb_weeks(), st, fb, 2025, 9, UCFG)["qb_id"].to_list() == ["star"]


# ---------------------------------------------------------------- n_eff is Kish (Σw)²/Σw²; recency stays on the rate too

ECFG = {**UCFG, "shrink_k_targets": 40, "shrink_k_carries": 60, "shrink_to_ffopportunity": 0.0}


def _week1_usage_pw(*, star_games: int = 17, rook_games: int = 0):
    """2025-only history for a 2026 week-1 prior. Star/wr2 on T; two average WRs set the positional mean."""
    rows = []
    for w in range(1, 18):
        rows += [
            (2025, w, "avg1", "U", "WR", 9, 0, 0, 30, 25, 0.3, 0.0, 1.0, 1.0, 0.7),
            (2025, w, "avg2", "U", "WR", 9, 0, 0, 30, 25, 0.3, 0.0, 1.0, 1.0, 0.6),
            (2025, w, "qb", "T", "QB", 0, 3, 30, 30, 25, 0.0, 0.1, 1.0, 1.0, 1.0),
            (2025, w, "rb1", "T", "RB", 0, 22, 0, 30, 25, 0.0, 0.9, 1.0, 1.0, 0.7),
        ]
        if w <= star_games:
            rows.append((2025, w, "wr1", "T", "WR", 18, 0, 0, 30, 25, 0.6, 0.0, 1.0, 1.0, 0.9))
            rows.append((2025, w, "wr2", "T", "WR", 12, 0, 0, 30, 25, 0.4, 0.0, 1.0, 1.0, 0.8))
        if w <= rook_games:
            rows.append((2025, w, "rook", "T", "WR", 18, 0, 0, 30, 25, 0.6, 0.0, 1.0, 1.0, 0.9))
    extra = (("T", "rook", "WR", "Rookie"),) if rook_games else ()
    return pl.DataFrame(rows, orient="row", schema=PW_COLS), _roster(extra=extra)


def _kish(weights) -> float:
    w = list(weights)
    s = sum(w)
    return (s * s) / sum(x * x for x in w)


def test_week1_starter_usage_lambda_is_kish_n_eff():
    pw, ros = _week1_usage_pw(star_games=17)
    u = usage.build(pw, ros, 2026, 1, UCFG)
    star = u.filter(pl.col("player_id") == "wr1").row(0, named=True)
    wr2 = u.filter(pl.col("player_id") == "wr2").row(0, named=True)
    g = common.with_weights(pw.filter(pl.col("player_id") == "wr1"), 2026, 1, UCFG)
    kish = _kish(g["w"].to_list())
    raw = 17.0
    assert star["n_eff"] == pytest.approx(kish)
    assert kish < raw
    k = float(UCFG["shrink_k_usage"])
    lam = kish / (kish + k)
    # four WRs share the same 17-game schedule → same Kish; shares 0.6, 0.4, 0.3, 0.3 → pos mean 0.4
    pre_star = lam * 0.6 + (1 - lam) * 0.4
    pre_wr2 = lam * 0.4 + (1 - lam) * 0.4
    assert star["target_share"] == pytest.approx(pre_star / (pre_star + pre_wr2))
    assert wr2["target_share"] == pytest.approx(pre_wr2 / (pre_star + pre_wr2))


def test_three_season_incumbent_kish_neff_below_raw_count():
    """51 games across S-3..S-1 is not 51 recent games. Kish must sit below raw count."""
    rows = []
    for season in (2023, 2024, 2025):
        for w in range(1, 18):
            rows += [
                (season, w, "avg1", "U", "WR", 9, 0, 0, 30, 25, 0.3, 0.0, 1.0, 1.0, 0.7),
                (season, w, "inc", "T", "WR", 18, 0, 0, 30, 25, 0.6, 0.0, 1.0, 1.0, 0.9),
                (season, w, "qb", "T", "QB", 0, 3, 30, 30, 25, 0.0, 0.1, 1.0, 1.0, 1.0),
                (season, w, "rb1", "T", "RB", 0, 22, 0, 30, 25, 0.0, 0.9, 1.0, 1.0, 0.7),
            ]
    pw = pl.DataFrame(rows, orient="row", schema=PW_COLS)
    ros = _roster(extra=[("T", "inc", "WR", "Incumbent")])
    u = usage.build(pw, ros, 2026, 1, UCFG)
    inc = u.filter(pl.col("player_id") == "inc").row(0, named=True)
    g = common.with_weights(pw.filter(pl.col("player_id") == "inc"), 2026, 1, UCFG)
    kish = _kish(g["w"].to_list())
    raw = 51.0
    assert inc["n_eff"] == pytest.approx(kish)
    assert g.height == 51
    assert kish < raw
    # visible gap: raw would give λ = 51/54; Kish does not
    print(f"3-season incumbent raw={raw:.0f} Kish n_eff={kish:.2f} λ_raw={raw/(raw+3):.3f} "
          f"λ_kish={kish/(kish+3):.3f}")


def _ols_slope(xs: list[float], ys: list[float]) -> float:
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = sum((x - mx) ** 2 for x in xs)
    return num / den


def _room_size_usage_inputs():
    """WR rooms of 2–6. Each extra WR is an independent 10% share, not a split of leftovers.

    Raw non-QB sum = 0.30 (WR1) + 0.20 (TE) + 0.10 (RB) + 0.10*(n-1). That is 0.80
    at 2 WRs and 1.20 at 6 WRs — the same inflation the live 2026 week-1 table
    showed (+2.1 pp at 3 WRs, −4.5 pp at 6). League WRs pin the positional mean.
    """
    rows = []
    roster = []
    for i in range(40):
        roster.append((f"L{i}", f"lg{i}", "WR", f"Lg {i}"))
        for w in range(1, 18):
            rows.append((2025, w, f"lg{i}", f"L{i}", "WR", 3.6, 0, 0, 30, 25, 0.12, 0.0, 1.0, 1.0, 0.6))
    for n in range(2, 7):
        team = f"R{n}"
        roster += [
            (team, f"wr1_{n}", "WR", f"WR1 {n}"),
            (team, f"te_{n}", "TE", f"TE {n}"),
            (team, f"rb_{n}", "RB", f"RB {n}"),
        ]
        for w in range(1, 18):
            rows += [
                (2025, w, f"wr1_{n}", team, "WR", 9.0, 0, 0, 30, 25, 0.3, 0.0, 1.0, 1.0, 0.9),
                (2025, w, f"te_{n}", team, "TE", 6.0, 0, 0, 30, 25, 0.2, 0.0, 1.0, 1.0, 0.8),
                (2025, w, f"rb_{n}", team, "RB", 3.0, 18, 0, 30, 25, 0.1, 0.9, 1.0, 1.0, 0.7),
            ]
            for j in range(n - 1):
                rows.append((2025, w, f"dep_{n}_{j}", team, "WR", 3.0, 0, 0, 30, 25, 0.1, 0.0, 1.0, 1.0, 0.5))
        for j in range(n - 1):
            roster.append((team, f"dep_{n}_{j}", "WR", f"Dep {n} {j}"))
    return pl.DataFrame(rows, orient="row", schema=PW_COLS), pl.DataFrame(
        roster, orient="row", schema=["team", "player_id", "position", "full_name"]
    )


def _wr1_renorm_delta_by_room(k: float = 3.0) -> list[tuple[int, float, float, float]]:
    """(room_size, post_shrink, post_renorm, renorm_delta) for the WR1 on each synthetic room."""
    pw, ros = _room_size_usage_inputs()
    cfg = {**UCFG, "shrink_k_usage": k}
    u = usage.build(pw, ros, 2026, 1, cfg)
    g = common.with_weights(pw, 2026, 1, cfg)
    raw = g.group_by("player_id").agg(
        common.n_eff_kish().alias("n_eff"),
        pl.col("position").last(),
        common.weighted_ratio("targets", "team_targets").alias("_target_share"),
    )
    pos_mean = raw.group_by("position").agg(
        ((pl.col("_target_share") * pl.col("n_eff")).sum() / pl.col("n_eff").sum()).alias("pm")
    )
    shrunk = (
        ros.join(raw, on="player_id")
        .join(pos_mean, on="position")
        .with_columns(common.shrink(pl.col("_target_share"), pl.col("n_eff"), pl.col("pm"), k).alias("shrunk"))
        .with_columns((pl.col("shrunk") / pl.col("shrunk").sum().over("team")).alias("renorm"))
    )
    out = []
    for n in range(2, 7):
        row = shrunk.filter(pl.col("player_id") == f"wr1_{n}").row(0, named=True)
        built = u.filter(pl.col("player_id") == f"wr1_{n}")["target_share"][0]
        assert built == pytest.approx(row["renorm"], abs=1e-9)
        out.append((n, float(row["shrunk"]), float(row["renorm"]), float(row["renorm"] - row["shrunk"])))
    return out


# Post-fix count-coefficient rule. Pre-registered 2026-09-12, before the
# usage-vector operator changes. Same spec as the 2025 player-week OLS:
# prior-season star RBs (2024 carry share ≥ 30%), week FE, cluster by team
# (G=30), n=565. After vector shrink the renorm delta is degenerate; this
# is the test that room size no longer predicts carry bias.
POST_FIX_COUNT_COEF_BASELINE = -0.038
POST_FIX_COUNT_COEF_BASELINE_SE = 0.014
POST_FIX_COUNT_COEF_HALVED = 0.019
# PASS: abs(coef) <= HALVED and the 95% cluster CI (t_29) covers 0.
# FAIL: abs(coef - BASELINE) <= BASELINE_SE  (holds near −3.8 pp/RB).
# ELSE: underpowered — more graded weeks, no verdict.


@pytest.mark.xfail(
    strict=True,
    reason="usage-vector: share still shrinks per-player toward a scalar then renormalizes; "
    "WR1 take depends on room size until that operator changes",
)
def test_wr1_renorm_delta_independent_of_room_size():
    """Scalar shrink-then-renorm makes WR1's take a function of how many WRs are rostered.

    After the share vector shrinks toward a team distribution this slope must sit near
    zero. Today it is steeply negative (depth mass inflated, then taken back
    proportionally). Keep this assertion; do not weaken it to a median-ratio target.
    """
    rows = _wr1_renorm_delta_by_room(k=3.0)
    sizes = [float(n) for n, _, _, _ in rows]
    deltas = [d for _, _, _, d in rows]
    slope = _ols_slope(sizes, deltas)
    # 0.5 pp per extra rostered WR. The 2026 week-1 live table ran +2.1 (3 WRs)
    # to −4.5 (6 WRs); this fixture reproduces the same sign pattern.
    assert abs(slope) < 0.005, (
        "renorm delta vs WR-room size must be flat; "
        f"slope={slope:.4f} pp/WR table="
        + ", ".join(f"{n}:{d:+.3f}" for n, _, _, d in rows)
    )


def _scraps_rb_usage_inputs():
    """Workhorse + a 2-carry RB over 11 games. League RBs pin the positional mean at 25%.

    n_eff is the game count, so λ = 11/14 and ~21% of the scraps share is the 25%
    RB mean. That is the Saylors case (2 carries / 11 games → 7.6% of DET carries).
    """
    rows = []
    roster = []
    for i in range(4):
        roster.append(("L", f"lg{i}", "RB", f"Lg {i}"))
        for w in range(1, 18):
            rows.append((2025, w, f"lg{i}", "L", "RB", 0, 6.25, 0, 30, 25, 0.0, 0.25, 1.0, 1.0, 0.5))
    roster += [
        ("T", "star", "RB", "Star"),
        ("T", "scraps", "RB", "Scraps"),
        ("T", "third", "RB", "Third"),
    ]
    for w in range(1, 18):
        rows.append((2025, w, "star", "T", "RB", 0, 22, 0, 30, 25, 0.0, 0.88, 1.0, 1.0, 0.9))
    for w in range(1, 12):
        rows.append((2025, w, "scraps", "T", "RB", 0, 2.0 if w == 1 else 0.0, 0, 30, 25, 0.0, 0.0, 1.0, 1.0, 0.1))
        rows.append((2025, w, "third", "T", "RB", 0, 1.0 if w == 1 else 0.0, 0, 30, 25, 0.0, 0.0, 1.0, 1.0, 0.1))
    return pl.DataFrame(rows, orient="row", schema=PW_COLS), pl.DataFrame(
        roster, orient="row", schema=["team", "player_id", "position", "full_name"]
    )


@pytest.mark.xfail(
    strict=True,
    reason="usage-vector: n_eff counts games, not opportunities; a 2-carry RB with 11 "
    "games inherits the positional mean until that operator changes",
)
def test_many_games_negligible_carries_get_negligible_share():
    """A player with many games and two career carries must not inherit the backfield.

    Room-size slope can go flat while this still fails: shrink is still toward a
    scalar, and λ is still games/(games+k). Vector shrink toward last season's
    team distribution should put this player near his 0.7% raw share; if it
    doesn't, n_eff in games needs its own fix. Do not loosen the 1% bound.
    """
    pw, ros = _scraps_rb_usage_inputs()
    u = usage.build(pw, ros, 2026, 1, UCFG)
    scraps = u.filter(pl.col("player_id") == "scraps").row(0, named=True)
    g = common.with_weights(pw.filter(pl.col("player_id") == "scraps"), 2026, 1, UCFG)
    assert scraps["n_eff"] == pytest.approx(_kish(g["w"].to_list()))
    assert scraps["carry_share"] < 0.01, (
        "2 carries across 11 games must stay near 1%, not inherit the RB mean; "
        f"carry_share={scraps['carry_share']:.4f}"
    )


def test_three_game_rookie_shrinks_harder_than_full_starter():
    pw, ros = _week1_usage_pw(star_games=17, rook_games=3)
    u = usage.build(pw, ros, 2026, 1, UCFG)
    star = u.filter(pl.col("player_id") == "wr1").row(0, named=True)
    rook = u.filter(pl.col("player_id") == "rook").row(0, named=True)
    g_star = common.with_weights(pw.filter(pl.col("player_id") == "wr1"), 2026, 1, UCFG)
    g_rook = common.with_weights(pw.filter(pl.col("player_id") == "rook"), 2026, 1, UCFG)
    assert rook["n_eff"] == pytest.approx(_kish(g_rook["w"].to_list()))
    assert star["n_eff"] == pytest.approx(_kish(g_star["w"].to_list()))
    assert rook["n_eff"] < star["n_eff"]
    # same raw 18/30 share; rook has less Kish trust, so less of the star rate after shrink+renorm
    assert rook["target_share"] < star["target_share"] - 0.02


def test_team_neff_is_kish_not_sum_w():
    """Team strength shrinks with Kish n_eff; the rate itself stays weighted."""
    rows = []
    for w in range(1, 9):
        rows.append(_game(2025, w, "AVG1"))
        rows.append(_game(2025, w, "AVG2"))
        rows.append(_game(2024, w, "HOT", points=24))
        rows.append(_game(2025, w, "HOT", points=40))
    games = pl.DataFrame(rows, orient="row", schema=COLS)
    p = team.build(games, 2025, 9, CFG)
    hot = p.teams.filter(pl.col("team") == "HOT").row(0, named=True)
    g = common.with_weights(games.filter(pl.col("team") == "HOT"), 2025, 9, CFG).with_columns(
        pl.lit(1.0).alias("games")
    )
    kish = _kish(g["w"].to_list())
    n_w = float(g["w"].sum())
    assert hot["n_eff"] == pytest.approx(kish)
    assert hot["n_eff"] != pytest.approx(n_w)          # not sum(w)
    assert hot["n_eff"] < 16.0                         # Kish < raw game count when weights decay
    weighted = float(g.select(common.weighted_ratio("points", "drives")).item())
    k = float(CFG["shrink_k_team"])
    lam = kish / (kish + k)
    expected = lam * weighted + (1 - lam) * p.league["off_ppd"]
    assert hot["off_ppd"] == pytest.approx(expected)
    lam_sum = n_w / (n_w + k)
    assert hot["off_ppd"] != pytest.approx(lam_sum * weighted + (1 - lam_sum) * p.league["off_ppd"])


def test_efficiency_neff_is_kish_on_touch_weights():
    rows = []
    for w in range(1, 18):
        # star: 10 targets, 80 rec yards every 2025 game
        rows.append((2025, w, "star", "WR", 10.0, 0.0, 7.0, 80.0, 0.0, 0.0, 0.0,
                     7.0, 80.0, 0.0, 0.0, 0.0))
        rows.append((2025, w, "avg", "WR", 10.0, 0.0, 6.0, 60.0, 0.0, 0.0, 0.0,
                     6.0, 60.0, 0.0, 0.0, 0.0))
    pw = pl.DataFrame(
        rows, orient="row",
        schema=["season", "week", "player_id", "position", "targets", "carries", "receptions",
                "rec_yds", "rush_yds", "rec_td", "rush_td", "rec_exp", "rec_yds_exp",
                "rush_yds_exp", "rec_td_exp", "rush_td_exp"],
    )
    e = efficiency.build(pw, 2026, 1, ECFG)
    star = e.filter(pl.col("player_id") == "star").row(0, named=True)
    g = common.with_weights(pw.filter(pl.col("player_id") == "star"), 2026, 1, ECFG)
    # each week is 10 unit observations of weight w → (Σ 10w)² / Σ 10 w² = 10 × Kish(w)
    kish = 10.0 * _kish(g["w"].to_list())
    assert star["n_targets"] == pytest.approx(kish)
    assert kish < 170.0
    lam = kish / (kish + ECFG["shrink_k_targets"])
    # positional ypt is (80*17+60*17)/(10*17*2) = 7.0; star raw 8.0
    expected = lam * 8.0 + (1 - lam) * 7.0
    assert star["yds_per_target"] == pytest.approx(expected)


def _opp_game(week, team, opponent, points, opp_points, drives=10):
    return {
        "season": 2025, "week": week, "game_id": f"{week}-{team}-{opponent}",
        "team": team, "opponent": opponent, "plays": 60, "drives": drives,
        "points": points, "fg_made": 1, "td": 2, "pass_td": 1, "pass_att": 30,
        "dropbacks": 32, "sacks": 2, "interceptions": 1, "neutral_pass_rate": 0.55,
        "opp_points": opp_points, "opp_drives": drives,
    }


def _opp_frame() -> pl.DataFrame:
    # A scores 30 on W. W allows 40 to X and 40 to Y in its other games, so A's
    # points came against a soft defense. Everyone else is near the league rate.
    rows = [
        _opp_game(1, "A", "W", 30, 20), _opp_game(1, "W", "A", 20, 30),
        _opp_game(2, "X", "W", 40, 20), _opp_game(2, "W", "X", 20, 40),
        _opp_game(3, "Y", "W", 40, 20), _opp_game(3, "W", "Y", 20, 40),
        _opp_game(4, "X", "Y", 20, 20), _opp_game(4, "Y", "X", 20, 20),
    ]
    return pl.DataFrame(rows)


def test_opponent_adjustment_lowers_points_scored_on_a_soft_defense():
    games = _opp_frame()
    raw = team.build(games, 2026, 1, {**CFG, "shrink_k_team": 0, "opponent_adjust": False})
    adj = team.build(games, 2026, 1, {**CFG, "shrink_k_team": 0, "opponent_adjust": True})
    raw_a = raw.teams.filter(pl.col("team") == "A")["off_ppd"][0]
    adj_a = adj.teams.filter(pl.col("team") == "A")["off_ppd"][0]
    assert raw_a == pytest.approx(3.0)
    assert adj_a < raw_a


def test_opponent_adjustment_requires_the_opponent_column():
    with pytest.raises(ValueError, match="opponent"):
        team.build(_frame(1), 2025, 9, {**CFG, "opponent_adjust": True})


def test_margin_shift_is_the_drive_scaled_rate_change():
    games = _opp_frame()
    off = team.build(games, 2026, 1, {**CFG, "shrink_k_team": 0})
    on = team.build(games, 2026, 1, {**CFG, "shrink_k_team": 0, "opponent_adjust": True})
    shift = team.margin_shift(off, on, "A", "X")
    assert shift is not None and shift != 0.0
    assert team.margin_shift(off, on, "NO", "X") is None


def test_roster_admits_active_override_when_feed_says_non_act():
    # A player the roster feed still lists EXE/RES enters the pool only through a manual
    # `active` override for that exact week (Jacobs wk7 2026: FantasyPros projected him,
    # nflverse roster had not moved off EXE).
    body = inspect.getsource(usage.load_roster)
    assert "lower(status) = 'active'" in body
    assert "week = {week}" in body
    assert "(r.status = 'ACT' or r.gsis_id in (select player_id from forced))" in body


def test_keep_newest_roster_team_drops_the_old_club_after_a_trade():
    # Bye week leaves the old club on an earlier roster after the player has already
    # been published on the new club. The newer week is the team he is on.
    df = pl.DataFrame({
        "week": [9, 10, 10],
        "team": ["PHI", "JAX", "DAL"],
        "player_id": ["00-0037073", "00-0037073", "other"],
        "full_name": ["Jordan Davis", "Jordan Davis", "Other"],
    })
    out = common.keep_newest_roster_team(df)
    davis = out.filter(pl.col("player_id") == "00-0037073")
    assert davis["team"].to_list() == ["JAX"]
    assert "week" not in out.columns
    assert set(out["player_id"]) == {"00-0037073", "other"}


def test_keep_newest_roster_team_leaves_a_same_week_tie():
    df = pl.DataFrame({
        "week": [10, 10],
        "team": ["PHI", "JAX"],
        "player_id": ["p", "p"],
    })
    out = common.keep_newest_roster_team(df)
    assert set(out["team"]) == {"PHI", "JAX"}
