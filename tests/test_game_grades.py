"""Tests for per-game divergence grades, confidence-interval edge/fade audit,
market-free probability calibration, and divergence drift detection."""
import polars as pl
import pytest

from nfl_edge.market import edge as edge_mod
from nfl_edge.results import game_grades as GG


def test_wilson_ci_bounds_and_empty():
    assert GG.wilson_ci(0, 0) == (None, None)
    lo, hi = GG.wilson_ci(68, 168)
    assert lo is not None and hi is not None
    assert 0.33 < lo < 0.405 < hi < 0.49
    lo0, hi0 = GG.wilson_ci(0, 10)
    assert lo0 == 0.0 and 0.0 < hi0 < 0.4
    lo1, hi1 = GG.wilson_ci(10, 10)
    assert hi1 == pytest.approx(1.0) and 0.6 < lo1 < 1.0


def test_game_cluster_roi_ci_couples_within_game_bets():
    assert GG.game_cluster_roi_ci({}) == (None, None)
    assert GG.game_cluster_roi_ci({"g1": [0.91]}) == pytest.approx((0.91, 0.91))

    # Positively correlated bets within the same game (2 bets per game, same outcome)
    # should have a wider cluster CI than treating all 20 bets as separate clusters.
    correlated = {f"g{i}": ([0.91, 0.91] if i % 2 == 0 else [-1.0, -1.0]) for i in range(10)}
    independent = {f"b{i}": ([0.91] if i < 10 else [-1.0]) for i in range(20)}
    c_lo, c_hi = GG.game_cluster_roi_ci(correlated, n_boot=2000, seed=7)
    i_lo, i_hi = GG.game_cluster_roi_ci(independent, n_boot=2000, seed=7)
    assert c_lo is not None and c_hi is not None and i_lo is not None and i_hi is not None
    assert (c_hi - c_lo) > (i_hi - i_lo)


def test_build_audit_rows_buckets_bands_and_fade_significance():
    rows = []
    # 20 winning 3-8% total bets across 20 games -> significant positive sim ROI, negative fade ROI
    for i in range(20):
        rows.append({
            "week": (i % 4) + 1,
            "game_id": f"2026_01_A_B_{i}",
            "market_type": "total",
            "side": "over",
            "edge": 0.05,
            "price": -110,
            "outcome": 1,
            "pnl": 100.0 / 110.0,
            "fade_outcome": 0,
            "fade_pnl": -1.0,
        })
    # Add an 8%+ +180 moneyline dog that loses while fade (-210) wins
    rows.append({
        "week": 1,
        "game_id": "2026_01_DOG",
        "market_type": "moneyline",
        "side": "away",
        "edge": 0.12,
        "price": 180,
        "outcome": 0,
        "pnl": -1.0,
        "fade_outcome": 1,
        "fade_pnl": 100.0 / 210.0,
    })

    audit = GG.build_audit_rows(2026, rows, n_boot=1000, seed=11)
    by_key = {(r["edge_bucket"], r["market_type"], r["price_band"]): r for r in audit}

    tot = by_key[("3-8%", "total", "all")]
    assert tot["n"] == 20
    assert tot["wins"] == 20 and tot["losses"] == 0
    assert tot["fade_wins"] == 0 and tot["fade_losses"] == 20
    assert tot["significant"] is True
    assert tot["sim_roi_ci_lo"] > 0
    assert tot["fade_roi_ci_hi"] < 0

    dog = by_key[("8%+", "moneyline", "+150+")]
    assert dog["n"] == 1
    assert dog["fade_roi"] == pytest.approx(100.0 / 210.0)


def test_fit_edge_shrink_is_market_free_and_as_of(monkeypatch):
    assert GG.fit_edge_shrink([]) == 1.0

    # Purely market-free inputs: only game_id, model_prob, outcome (no market_prob/close_line/edge).
    # Model predicts 0.85 when true outcome rate is 0.60 -> beta < 1.0 damps confidence toward 0.5.
    train = []
    for i in range(60):
        train.append({"game_id": f"g{i}", "model_prob": 0.85, "outcome": 1 if i < 36 else 0})
        train.append({"game_id": f"g{i}", "model_prob": 0.15, "outcome": 0 if i < 36 else 1})

    beta = GG.fit_edge_shrink(train, k_games=60.0)
    assert 0.30 <= beta < 1.0
    damped_hi = GG.apply_prob_calibration(0.85, beta)
    damped_lo = GG.apply_prob_calibration(0.15, beta)
    assert 0.50 < damped_hi < 0.85
    assert damped_hi + damped_lo == pytest.approx(1.0)

    seen_sql: list[str] = []
    monkeypatch.setattr(GG, "read_sql", lambda sql, params=None: seen_sql.append(sql) or pl.DataFrame())
    GG.load_calibration_history(2026, 8)
    assert len(seen_sql) == 1
    sql = seen_sql[0].lower()
    assert "sr.season < %s or (sr.season = %s and sr.week < %s)" in sql
    for forbidden in ("market_prob", "close_line", "spread_line", "total_line", "price"):
        assert forbidden not in sql


def test_snapshot_edges_prob_beta_damps_without_touching_market_prob():
    draws = pl.DataFrame({
        "home_pts": [27, 24, 31, 28, 30, 21, 27, 34, 24, 28],
        "away_pts": [17, 20, 14, 17, 20, 24, 14, 17, 17, 13],
    })
    snap = {
        "id": 99,
        "game_id": "2026_12_BUF_KC",
        "spread_line": 3.5,
        "total_line": 44.5,
        "home_spread_odds": -110,
        "away_spread_odds": -110,
        "over_odds": -110,
        "under_odds": -110,
        "home_moneyline": -175,
        "away_moneyline": 150,
    }
    c = {"kelly_multiplier": 0.25, "default_price": -110}
    raw = edge_mod.snapshot_edges(draws, snap, c, prob_beta=1.0)
    cal = edge_mod.snapshot_edges(draws, snap, c, prob_beta=0.6)

    raw_by = {(r["market_type"], r["side"]): r for r in raw}
    cal_by = {(r["market_type"], r["side"]): r for r in cal}
    for k in raw_by:
        assert cal_by[k]["market_prob"] == pytest.approx(raw_by[k]["market_prob"])
        assert abs(cal_by[k]["model_prob"] - 0.5) <= abs(raw_by[k]["model_prob"] - 0.5) + 1e-12
    for mt, s1, s2 in (("spread", "home", "away"), ("total", "over", "under"), ("moneyline", "home", "away")):
        assert cal_by[(mt, s1)]["model_prob"] + cal_by[(mt, s2)]["model_prob"] == pytest.approx(1.0)


def test_check_divergence_drift_flags_monotonic_increase_and_passes_non_increasing():
    short = GG.check_divergence_drift([{"week": 1, "mean_max_edge_pct": 0.05, "mean_abs_spread_gap": 1.5}], window=4)
    assert short["checked"] is False
    assert short["drift_increasing"] is False

    increasing = GG.check_divergence_drift([
        {"season": 2026, "week": 8, "mean_max_edge_pct": 0.06, "mean_abs_spread_gap": 1.8},
        {"season": 2026, "week": 9, "mean_max_edge_pct": 0.07, "mean_abs_spread_gap": 1.7},
        {"season": 2026, "week": 10, "mean_max_edge_pct": 0.08, "mean_abs_spread_gap": 1.6},
        {"season": 2026, "week": 11, "mean_max_edge_pct": 0.09, "mean_abs_spread_gap": 1.5},
    ], window=4)
    assert increasing["checked"] is True
    assert increasing["edge_increasing"] is True
    assert increasing["drift_increasing"] is True

    non_increasing = GG.check_divergence_drift([
        {"season": 2026, "week": 7, "mean_max_edge_pct": 0.092, "mean_abs_spread_gap": 2.25},
        {"season": 2026, "week": 8, "mean_max_edge_pct": 0.079, "mean_abs_spread_gap": 1.96},
        {"season": 2026, "week": 10, "mean_max_edge_pct": 0.096, "mean_abs_spread_gap": 1.64},
        {"season": 2026, "week": 11, "mean_max_edge_pct": 0.102, "mean_abs_spread_gap": 1.85},
    ], window=4)
    assert non_increasing["checked"] is True
    assert non_increasing["drift_increasing"] is False
