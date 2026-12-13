"""Spec for the realized-outcome calibration layer and the untargeted-attempt fix.

Interfaces under test:
    players.allocate(..., target_rate=r): team targets ~ Bin(pass_att, r); QB keeps every attempt
    priors.role.recent_offense_share(rows, games) -> {player_id: best offense share}
    priors.calibration.fit(cells, k) -> factors (1.0 = no change; none without evidence)
    priors.calibration.apply_usage(usage, factors, shares, starters, min_pct) -> usage
    priors.calibration.apply_teams(teams, factors) -> teams
"""
import numpy as np
import polars as pl
import pytest

from nfl_edge.config import load_yaml
from nfl_edge.priors import calibration as K
from nfl_edge.priors import grade_feedback as GF
from nfl_edge.priors import role
from nfl_edge.sim import game, players

CFG = load_yaml("sim.yaml")


# --------------------------------------------------------------- untargeted attempts

def _draws(n=3000):
    tp = game.TeamPrior(team="H", drives_mean=10.8, plays_per_drive=5.7, neutral_pass_rate=0.59,
                        off_ppd=2.13, def_ppd_allowed=2.13, fg_per_drive=0.16, pass_td_share=0.62,
                        int_rate=0.021, sack_rate=0.066)
    ctx = game.GameContext(home_field_pts=0.0, rest_diff_days=0, wind_mph=0.0, roof="outdoors")
    return game.simulate_game(tp, tp, ctx, n, np.random.default_rng(2), CFG,
                              {"drives_mean": 10.8, "off_ppd": 2.13, "def_ppd_allowed": 2.13})


def _usage(qb2=False):
    rows = [("qb", "QB", True, False, 0.0, 0.10, 0.0, 0.12),
            ("qb2", "QB", False, True, 0.0, 0.0, 0.0, 0.0),
            ("rb", "RB", False, False, 0.15, 0.80, 0.15, 0.80),
            ("wr", "WR", False, False, 0.55, 0.10, 0.55, 0.08),
            ("te", "TE", False, False, 0.30, 0.0, 0.30, 0.0)]
    if not qb2:
        rows = [r for r in rows if r[0] != "qb2"]
    return pl.DataFrame(rows, orient="row", schema=[
        "player_id", "position", "is_qb1", "is_qb2", "target_share", "carry_share",
        "rz_target_share", "rz_carry_share"]).with_columns(pl.lit("H").alias("team"))


def _eff(u):
    return u.select("player_id").with_columns(
        pl.lit(0.66).alias("catch_rate"), pl.lit(11.0).alias("yds_per_rec"),
        pl.lit(4.3).alias("yds_per_carry"))


def test_targets_thinned_but_qb_keeps_every_attempt():
    d = _draws()
    u = _usage()
    p = players.allocate(d.home, u, _eff(u), CFG, np.random.default_rng(3), target_rate=0.953)
    qb = p.player_ids.index("qb")
    assert (p.targets.sum(axis=0) <= d.home.pass_att).all()
    assert abs(p.targets.sum() / d.home.pass_att.sum() - 0.953) < 0.01
    assert (p.pass_att[qb] == d.home.pass_att).all()
    assert (p.cmp[qb] == p.rec.sum(axis=0)).all()
    assert (p.pass_yds[qb] == p.rec_yds.sum(axis=0)).all()
    assert (p.pass_td[qb] == p.rec_td.sum(axis=0)).all()


def test_two_passers_still_own_every_attempt_with_untargeted_throws():
    d = _draws()
    u = _usage(qb2=True).with_columns(pl.lit(0.85).alias("qb_att_share"))
    p = players.allocate(d.home, u, _eff(u), CFG, np.random.default_rng(4), target_rate=0.953)
    q1, q2 = p.player_ids.index("qb"), p.player_ids.index("qb2")
    assert (p.pass_att[q1] + p.pass_att[q2] == d.home.pass_att).all()
    assert (p.cmp[q1] + p.cmp[q2] == p.rec.sum(axis=0)).all()
    assert (p.pass_yds[q1] + p.pass_yds[q2] == p.rec_yds.sum(axis=0)).all()


def test_default_target_rate_keeps_old_behavior():
    d = _draws(500)
    u = _usage()
    p = players.allocate(d.home, u, _eff(u), CFG, np.random.default_rng(3))
    assert (p.targets.sum(axis=0) == d.home.pass_att).all()


# --------------------------------------------------------------- role shares

def test_recent_offense_share_uses_the_teams_last_games():
    rows = [{"player_id": "a", "team": "SF", "week": w, "offense_pct": pct}
            for w, pct in ((2, 0.15), (3, 0.0), (5, 0.0))]
    rows.append({"player_id": "b", "team": "SF", "week": 1, "offense_pct": 0.6})
    assert role.recent_offense_share(rows, games=3) == {"a": 0.15}
    assert role.recent_offense_share(rows, games=2) == {"a": 0.0}


# --------------------------------------------------------------- fitting

def _cells(n_games=100, proj_pa=34.0, act_pa=32.0, proj_car=26.0, act_car=27.0,
           proj_qbc=5.5, act_qbc=4.0, proj_t=(6.0, 19.0, 9.0), act_t=(5.6, 18.0, 7.4)):
    return [{"proj_pass_att": proj_pa, "act_pass_att": act_pa, "proj_carries": proj_car,
             "act_carries": act_car, "proj_qb_carries": proj_qbc, "act_qb_carries": act_qbc,
             "proj_rb_targets": proj_t[0], "act_rb_targets": act_t[0],
             "proj_wr_targets": proj_t[1], "act_wr_targets": act_t[1],
             "proj_te_targets": proj_t[2], "act_te_targets": act_t[2]} for _ in range(n_games)]


def test_fit_without_evidence_is_no_change():
    f = K.fit([], k=32)
    assert f == K.NO_CHANGE


def test_fit_ratios_shrunk_by_sample_size():
    f = K.fit(_cells(n_games=96), k=32)          # weight 96 / 128 = 0.75
    raw_pass = (32 / 59) / (34 / 60)
    assert f["pass_rate"] == pytest.approx(1 + 0.75 * (raw_pass - 1))
    assert f["qb_carry"] == pytest.approx(1 + 0.75 * (4.0 / 5.5 - 1))
    raw_te = (7.4 / 31.0) / (9.0 / 34.0)
    assert f["target_TE"] == pytest.approx(1 + 0.75 * (raw_te - 1))


def test_fit_clips_extreme_ratios():
    f = K.fit(_cells(n_games=10_000, proj_qbc=5.0, act_qbc=1.0), k=32)
    assert f["qb_carry"] == pytest.approx(K.CLIP[0])


# --------------------------------------------------------------- applying

def _team_usage():
    return pl.DataFrame({
        "team": ["SF"] * 6,
        "player_id": ["qb", "rb1", "rb3", "wr1", "wr2", "te1"],
        "position": ["QB", "RB", "RB", "WR", "WR", "TE"],
        "target_share": [0.0, 0.15, 0.05, 0.35, 0.20, 0.25],
        "carry_share": [0.15, 0.60, 0.20, 0.05, 0.0, 0.0],
        "rz_target_share": [0.0, 0.15, 0.05, 0.35, 0.20, 0.25],
        "rz_carry_share": [0.15, 0.60, 0.20, 0.05, 0.0, 0.0],
    })


def test_apply_usage_scales_and_renormalizes():
    f = {**K.NO_CHANGE, "qb_carry": 0.7, "target_TE": 0.9}
    out = K.apply_usage(_team_usage(), f, shares={}, starters=set(), min_pct=0.10)
    for c in ("target_share", "carry_share", "rz_target_share", "rz_carry_share"):
        assert out[c].sum() == pytest.approx(1.0)
    by = {r["player_id"]: r for r in out.to_dicts()}
    assert by["qb"]["carry_share"] < 0.15 and by["rb1"]["carry_share"] > 0.60
    assert by["te1"]["target_share"] < 0.25


def test_apply_usage_zeroes_players_without_an_offensive_role():
    out = K.apply_usage(_team_usage(), K.NO_CHANGE, shares={"rb3": 0.0, "wr2": 0.4},
                        starters=set(), min_pct=0.10)
    by = {r["player_id"]: r for r in out.to_dicts()}
    assert by["rb3"]["carry_share"] == 0 and by["rb3"]["target_share"] == 0
    assert out["carry_share"].sum() == pytest.approx(1.0)
    # a starter is never zeroed, and no evidence means no change
    kept = K.apply_usage(_team_usage(), K.NO_CHANGE, shares={"rb3": 0.0}, starters={"rb3"},
                         min_pct=0.10)
    assert kept.filter(pl.col("player_id") == "rb3")["carry_share"][0] > 0


def test_apply_teams_scales_pass_rate():
    teams = pl.DataFrame({"team": ["SF"], "neutral_pass_rate": [0.60]})
    out = K.apply_teams(teams, {**K.NO_CHANGE, "pass_rate": 0.95})
    assert out["neutral_pass_rate"][0] == pytest.approx(0.57)


# --------------------------------------------------------------- graded misses

def _qb_grade(season, week, proj_yds, proj_att, act_yds, act_att, player_id=None):
    return {
        "season": season, "week": week, "player_id": player_id,
        "proj_pass_yds": proj_yds, "proj_pass_att": proj_att,
        "actual_pass_yds": act_yds, "actual_pass_att": act_att,
    }


def _total_grade(season, week, sim_total, actual_total):
    return {"season": season, "week": week, "sim_total": sim_total, "actual_total": actual_total}


def _shrunk(raw: float, n: int, k: float = 32.0) -> float:
    w = n / (n + k)
    return min(K.CLIP[1], max(K.CLIP[0], 1.0 + w * (raw - 1.0)))


def test_grade_fit_without_history_is_no_change():
    assert GF.fit([], [], 2026, 5, k=32) == {**GF.NO_CHANGE, "qb_factors": {}}


def test_split_misses_get_no_trust_and_a_small_sample_stays_near_the_league():
    assert GF._trust([10.0, -10.0, 10.0, -10.0], 32) == 0.0
    assert GF._trust([1.0, 1.0, 1.0, 1.0], 4) == pytest.approx(0.5)
    # Eight small misses one way and one huge miss the other. The huge game does
    # not erase the eight: same=8, n=9, n_eff=7, trust=7/11.
    assert GF._trust([-1.0] * 8 + [100.0], 4) == pytest.approx(7 / 11)


def test_one_outlier_does_not_erase_the_typical_miss():
    typical = [_qb_grade(2026, 1, 210.0, 30.0, 180.0, 30.0, player_id="qb") for _ in range(8)]
    outlier = _qb_grade(2026, 1, 210.0, 30.0, 800.0, 30.0, player_id="qb")
    fitted = GF.fit(typical + [outlier], [], 2026, 2, k=32)
    assert fitted["qb_ypa"] < 1.0
    short = [_total_grade(2026, 1, 44.0, 42.0) for _ in range(8)]
    blowout = _total_grade(2026, 1, 44.0, 90.0)
    totals = GF.fit([], short + [blowout], 2026, 2, k=32)
    assert totals["total"] < 1.0


def test_ypa_trust_follows_efficiency_not_attempt_volume():
    # Six games: fewer yards and a lower rate. Three games: fewer yards on far
    # fewer attempts, so the rate is higher. The typical game was less efficient,
    # so the factor falls even though the yard-weighted rate across all nine rises.
    short = [_qb_grade(2026, 1, 200.0, 40.0, 190.0, 40.0) for _ in range(6)]
    volume = [_qb_grade(2026, 1, 300.0, 50.0, 240.0, 20.0) for _ in range(3)]
    fitted = GF.fit(short + volume, [], 2026, 2, k=4)
    assert fitted["qb_ypa"] < 1.0
    league = [_qb_grade(2026, 1, 200.0, 30.0, 160.0, 30.0, player_id="other") for _ in range(40)]
    one = _qb_grade(2026, 1, 200.0, 30.0, 80.0, 30.0, player_id="new")
    fitted = GF.fit(league + [one], [], 2026, 2, k=32, pool_k=8)
    assert fitted["qb_ypa"] < 1.0
    assert fitted["qb_factors"]["other"] < fitted["qb_factors"]["new"] < 1.0


def test_two_runs_of_the_same_week_count_as_one_miss():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    old = {
        **_qb_grade(2026, 1, 240.0, 30.0, 180.0, 30.0, player_id="qb"),
        "run_id": "old", "graded_at": datetime(2026, 9, 8, tzinfo=et),
    }
    new = {
        **_qb_grade(2026, 1, 240.0, 30.0, 210.0, 30.0, player_id="qb"),
        "run_id": "new", "graded_at": datetime(2026, 9, 9, tzinfo=et),
    }
    assert GF.fit([old, new], [], 2026, 2) == GF.fit([new], [], 2026, 2)


def test_prior_season_week_18_is_not_a_graded_miss():
    rested = [_qb_grade(2025, 18, 100.0, 20.0, 10.0, 20.0) for _ in range(40)]
    played = [_qb_grade(2025, 10, 200.0, 30.0, 160.0, 30.0) for _ in range(40)]
    fitted = GF.fit(rested + played, [], 2026, 1, k=32)
    only_played = GF.fit(played, [], 2026, 1, k=32)
    assert fitted["qb_ypa"] == pytest.approx(only_played["qb_ypa"])


def test_qb_grade_uses_the_player_factor_and_leaves_the_total_alone():
    qb = pl.DataFrame({
        "team": ["SF", "KC"],
        "qb_id": ["low", "other"],
        "qb_pass_factor": [1.0, 1.0],
    })
    out = GF.apply_qb(qb, 0.95, {"low": 0.80})
    assert out["qb_pass_factor"].to_list() == pytest.approx([0.80, 0.95])


def test_grade_fit_excludes_the_target_week_and_matches_volume_shrink():
    history = [_qb_grade(2026, 4, 210.0, 30.0, 240.0, 30.0) for _ in range(96)]
    leak = _qb_grade(2026, 5, 10.0, 10.0, 100.0, 10.0)
    earlier = _total_grade(2025, 10, 40.0, 48.0)
    same_week = _total_grade(2026, 5, 40.0, 80.0)
    f = GF.fit(history + [leak], [earlier, same_week], 2026, 5, k=32)
    assert f["qb_ypa"] == pytest.approx(_shrunk(8.0 / 7.0, 96))
    assert f["total"] == pytest.approx(_shrunk(48.0 / 40.0, 1))


def test_grade_fit_clips_like_volume_calibration():
    rows = [_qb_grade(2025, 1, 300.0, 30.0, 30.0, 30.0) for _ in range(10_000)]
    games = [_total_grade(2025, 1, 70.0, 20.0) for _ in range(10_000)]
    f = GF.fit(rows, games, 2026, 1, k=32)
    assert f["qb_ypa"] == pytest.approx(K.CLIP[0])
    assert f["total"] == pytest.approx(K.CLIP[0])


def test_grade_fit_ignores_rows_with_no_attempts():
    rows = [
        _qb_grade(2026, 1, 0.0, 0.0, 0.0, 0.0),
        _qb_grade(2026, 1, 210.0, 30.0, 240.0, 30.0),
    ]
    f = GF.fit(rows, [], 2026, 2, k=32)
    assert f["qb_ypa"] == pytest.approx(_shrunk(8.0 / 7.0, 1))


def test_turned_off_grade_channel_stays_at_one():
    f = GF.fit(
        [_qb_grade(2026, 1, 210.0, 30.0, 240.0, 30.0)],
        [_total_grade(2026, 1, 40.0, 48.0)],
        2026, 2, k=32,
    )
    masked = GF.mask_off(f, ["qb_ypa"])
    assert masked["qb_ypa"] == 1.0
    assert masked["total"] == pytest.approx(f["total"])
    assert masked["total"] != pytest.approx(1.0)


def test_qb_grade_factor_changes_pass_factor_only():
    qb = pl.DataFrame({
        "team": ["SF"],
        "qb_id": ["q1"],
        "qb_ypa": [7.2],
        "team_ypa": [6.9],
        "qb_pass_factor": [1.05],
        "qb_att_share": [1.0],
        "n_att": [200.0],
    })
    out = GF.apply_qb(qb, 0.9)
    assert out["qb_pass_factor"][0] == pytest.approx(1.05 * 0.9)
    assert out["qb_att_share"][0] == 1.0
    assert out["qb_ypa"][0] == pytest.approx(7.2)
    assert out["team_ypa"][0] == pytest.approx(6.9)
    assert out["n_att"][0] == pytest.approx(200.0)


def test_total_grade_factor_scales_scoring_rate_only():
    teams = pl.DataFrame({
        "team": ["H", "A"],
        "off_ppd": [2.0, 2.4],
        "def_ppd_allowed": [2.1, 1.9],
        "neutral_pass_rate": [0.58, 0.60],
    })
    out = GF.apply_scoring(teams, 0.9)
    assert out["off_ppd"].to_list() == pytest.approx([1.8, 2.16])
    assert out["def_ppd_allowed"].to_list() == pytest.approx([2.1, 1.9])
    assert out["neutral_pass_rate"].to_list() == pytest.approx([0.58, 0.60])


def test_keep_channel_requires_the_interval_below_zero():
    assert GF.keep_channel([-1.0] * 40) is True
    assert GF.keep_channel([0.4] * 40) is False
    noise = list(np.random.default_rng(0).normal(0.0, 1.0, size=80))
    assert GF.keep_channel(noise) is False


def test_elo_and_qb_factor_keep_draw_invariants():
    tp = game.TeamPrior(
        team="H", drives_mean=10.8, plays_per_drive=5.7, neutral_pass_rate=0.59,
        off_ppd=2.13 * 1.15 ** 0.6, def_ppd_allowed=2.13, fg_per_drive=0.16,
        pass_td_share=0.62, int_rate=0.021, sack_rate=0.066,
    )
    ctx = game.GameContext(home_field_pts=1.5, rest_diff_days=0, wind_mph=0.0, roof="outdoors")
    d = game.simulate_game(
        tp, tp, ctx, 800, np.random.default_rng(7), CFG,
        {"drives_mean": 10.8, "off_ppd": 2.13, "def_ppd_allowed": 2.13},
        elo_margin=4.0,
    )
    u = _usage()
    eff = _eff(u).with_columns((pl.col("yds_per_rec") * 1.15).alias("yds_per_rec"))
    p = players.allocate(d.home, u, eff, CFG, np.random.default_rng(8), target_rate=0.953)
    qb = p.player_ids.index("qb")
    assert (p.pass_yds[qb] == p.rec_yds.sum(axis=0)).all()
    assert (p.pass_td[qb] == p.rec_td.sum(axis=0)).all()
    assert (p.rec_td.sum(axis=0) == d.home.pass_td).all()
    assert (p.rush_td.sum(axis=0) == d.home.rush_td).all()
