"""Paired replay scoring. The simulator moves when the grade changes; the same rows do not."""
import numpy as np
import polars as pl
import pytest

from nfl_edge.config import load_yaml
from nfl_edge.priors import grade_feedback as GF
from nfl_edge.results import grade_replay as R
from nfl_edge.sim import game

CFG = load_yaml("sim.yaml")


def _game(off_ppd: float, elo: float, seed: int = 7):
    tp = game.TeamPrior(
        team="H", drives_mean=10.8, plays_per_drive=5.7, neutral_pass_rate=0.59,
        off_ppd=off_ppd, def_ppd_allowed=2.13, fg_per_drive=0.16, pass_td_share=0.62,
        int_rate=0.021, sack_rate=0.066,
    )
    away = game.TeamPrior(
        team="A", drives_mean=10.8, plays_per_drive=5.7, neutral_pass_rate=0.59,
        off_ppd=2.13, def_ppd_allowed=2.13, fg_per_drive=0.16, pass_td_share=0.62,
        int_rate=0.021, sack_rate=0.066,
    )
    ctx = game.GameContext(home_field_pts=0.0, rest_diff_days=0, wind_mph=0.0, roof="outdoors")
    league = {"drives_mean": 10.8, "off_ppd": 2.13, "def_ppd_allowed": 2.13}
    return game.simulate_game(tp, away, ctx, 600, np.random.default_rng(seed), CFG, league, elo_margin=elo)


def test_same_seed_moves_when_the_grade_moves():
    base = _game(2.13, 0.0)
    elo = _game(2.13, 4.0)
    hotter = _game(2.13 * 1.15, 0.0)
    assert (elo.home.pts - elo.away.pts).mean() > (base.home.pts - base.away.pts).mean()
    assert (hotter.home.pts + hotter.away.pts).mean() > (base.home.pts + base.away.pts).mean()
    again = _game(2.13, 0.0)
    assert again.home.pts.mean() == pytest.approx(base.home.pts.mean())


def test_regrading_the_same_rows_does_not_change_the_factor():
    rows = [{
        "season": 2026, "week": 1, "player_id": "qb",
        "proj_pass_yds": 250.0, "proj_pass_att": 30.0,
        "actual_pass_yds": 200.0, "actual_pass_att": 30.0,
    }]
    assert GF.fit(rows, [], 2026, 2) == GF.fit(list(rows), [], 2026, 2)


def test_a_future_result_does_not_change_this_week():
    past = {
        "season": 2026, "week": 1, "player_id": "qb",
        "proj_pass_yds": 240.0, "proj_pass_att": 30.0,
        "actual_pass_yds": 210.0, "actual_pass_att": 30.0,
    }
    future = {**past, "week": 3, "actual_pass_yds": 80.0}
    assert GF.fit([past], [], 2026, 2) == GF.fit([past, future], [], 2026, 2)


def test_score_week_skips_an_unplayed_game_and_a_quarterback_without_attempts():
    proj_games = pl.DataFrame({
        "game_id": ["g1", "g2"],
        "mean_spread": [3.0, 7.0],
        "mean_total": [44.0, 41.0],
    })
    proj_players = pl.DataFrame({
        "game_id": ["g1", "g1"],
        "player_id": ["qb", "wr"],
        "team": ["H", "H"],
        "position": ["QB", "WR"],
        "stat_summary": [
            {"pass_yds": {"mean": 250.0}, "fpts_ppr": {"mean": 18.0}},
            {"fpts_ppr": {"mean": 12.0}},
        ],
    })
    actual_games = pl.DataFrame({
        "game_id": ["g1", "g2"],
        "margin": [7.0, None],
        "total": [40.0, None],
    })
    actual_players = pl.DataFrame({
        "player_id": ["qb", "wr"],
        "pass_yds": [200.0, 0.0],
        "pass_att": [30.0, 0.0],
        "fpts_ppr": [14.0, 10.0],
    })
    rows = R.score_week(proj_games, proj_players, actual_games, actual_players)
    assert [row["game_id"] for row in rows] == ["g1"]
    assert rows[0]["margin_err"] == pytest.approx(4.0)
    assert rows[0]["total_err"] == pytest.approx(4.0)
    assert rows[0]["qb_err"] == pytest.approx(50.0)
    assert rows[0]["fpts_err"] == pytest.approx(3.0)


def test_both_starting_quarterbacks_enter_the_yard_error():
    proj_games = pl.DataFrame({"game_id": ["g1"], "mean_spread": [0.0], "mean_total": [44.0]})
    proj_players = pl.DataFrame({
        "game_id": ["g1", "g1", "g1"],
        "player_id": ["home", "backup", "away"],
        "team": ["H", "H", "A"],
        "position": ["QB", "QB", "QB"],
        "stat_summary": [
            {"pass_yds": {"mean": 250.0}},
            {"pass_yds": {"mean": 40.0}},
            {"pass_yds": {"mean": 200.0}},
        ],
    })
    actual_games = pl.DataFrame({"game_id": ["g1"], "margin": [0.0], "total": [44.0]})
    actual_players = pl.DataFrame({
        "player_id": ["home", "backup", "away"],
        "pass_yds": [200.0, 10.0, 190.0],
        "pass_att": [30.0, 4.0, 28.0],
        "fpts_ppr": [None, None, None],
    })
    rows = R.score_week(proj_games, proj_players, actual_games, actual_players)
    assert rows[0]["qb_err"] == pytest.approx((50.0 + 10.0) / 2)


def test_compare_errors_keeps_a_channel_only_when_every_resample_improved():
    baseline = [{"game_id": f"g{i}", "margin_err": 10.0, "total_err": 8.0, "qb_err": 40.0, "fpts_err": 5.0}
                for i in range(30)]
    better = [{**row, "margin_err": 8.0} for row in baseline]
    worse = [{**row, "margin_err": 12.0} for row in baseline]
    kept = R.compare_errors(baseline, better)
    dropped = R.compare_errors(baseline, worse)
    assert kept["margin"]["change"] == pytest.approx(-2.0)
    assert kept["margin"]["keep"] is True
    assert dropped["margin"]["keep"] is False
    assert kept["n_games"] == 30


def test_variants_leave_the_baseline_unadjusted():
    named = dict(R.variants({"elo_k": 0.2, "grade_feedback_off": []}))
    assert named["baseline"]["elo_k"] == 0
    assert set(named["baseline"]["grade_feedback_off"]) == {"qb_ypa", "total"}
    assert named["combined"]["grade_feedback_off"] == []
    assert named["combined"]["elo_k"] == 0.03
    assert named["qb_ypa"]["grade_feedback_off"] == ["total"]
    assert named["total"]["grade_feedback_off"] == ["qb_ypa"]


def test_failed_draw_invariant_is_named():
    checks = pl.DataFrame({
        "game_id": ["g1", "g1"],
        "check_name": ["td_sum", "qb_totals"],
        "passed": [False, True],
        "severity": ["invariant", "invariant"],
    })
    assert R.failed_draw_invariants(checks) == ["g1 td_sum"]
