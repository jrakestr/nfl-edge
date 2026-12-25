"""Card settlement: only the quoted line, pre-kickoff candidates and final DK scores."""
from datetime import date, datetime, timedelta

import polars as pl
import pytest

from nfl_edge import db
from nfl_edge.agents import card
from nfl_edge.results import grade, slate_actuals

KICK = datetime(2026, 12, 13, 13, tzinfo=grade.ET)
GAME = {
    "game_id": "g", "gameday": date(2026, 12, 13), "gametime": "13:00",
    "result": 4, "total": 40,
}
BET = {
    "id": "c", "kind": "bet", "ref_key": "bet:g:spread:home", "status": "published",
    "game_id": "g", "run_id": "original", "created_at": KICK - timedelta(hours=2),
    "run_created_at": KICK - timedelta(days=1),
    "payload": {"market_line_id": 42, "market_type": "spread", "side": "home", "line": -3.5,
                "price": 120, "stake_flat": 1.0, "stake_kelly": 0.02},
}
RESULT = {
    "market_line_id": 42, "market_type": "spread", "side": "home", "line": 3.5,
    "ref_id": "g", "run_id": "original", "predated_kickoff": True, "price": 120,
    "is_last_snapshot": False, "outcome": 1, "pnl": 1.2, "clv_points": 1.0,
}
PLAYERS = [f"p{i}" for i in range(8)] + ["WAS_DST"]
LINEUP = {
    **BET, "id": "l", "kind": "lineup", "ref_key": "lineup:1", "game_id": None,
    "slate": "2026_15_main",
    "payload": {"player_ids": PLAYERS, "dk_ids": [str(i) for i in range(9)],
                "slots": ["QB", "RB1", "RB2", "WR1", "WR2", "WR3", "TE", "FLEX", "DST"],
                "proj_fpts": 150},
}
ACTUALS = {p: {"state": "final", "dk_pts": 11.25, "game_id": "g"} for p in PLAYERS}


def test_original_snapshot_and_run_not_the_close_or_a_resim():
    close = {**RESULT, "market_line_id": 43, "is_last_snapshot": True,
             "line": 4.5, "outcome": 0, "pnl": -1, "clv_points": 0.0}
    others = [{**BET, "status": s} for s in ("superseded", "withheld", "needs_human")]
    graded = card.grade_bets([BET, *others], [
        RESULT, close, {**RESULT, "run_id": "newer", "pnl": -1},
    ])
    assert len(graded) == 1
    assert graded[0]["pnl"] == pytest.approx(1.2)
    assert graded[0]["pnl_kelly"] == pytest.approx(0.024)
    assert graded[0]["clv_points"] == 1.0


@pytest.mark.parametrize("change", [
    {"run_id": "other"}, {"market_line_id": 43}, {"ref_id": "other"}, {"side": "away"},
    {"market_type": "total"}, {"predated_kickoff": False}, {"line": -3.5},
    {"price": 115}, {"pnl": None}, {"outcome": None},
])
def test_incomplete_or_different_result_blocks_grading(change):
    with pytest.raises(RuntimeError, match="bet:g:spread:home"):
        card.grade_bets([BET], [{**RESULT, **change}])


def test_missing_line_id_or_ambiguous_results_never_fall_back():
    with pytest.raises(RuntimeError, match="market_line_id"):
        card.grade_bets([{**BET, "payload": {**BET["payload"], "market_line_id": None}}],
                        [RESULT])
    with pytest.raises(RuntimeError, match="ambiguous"):
        card.grade_bets([BET], [RESULT, RESULT])


def test_weighted_returns_do_not_quarter_the_fraction_twice_and_pushes_count():
    win = card.grade_bets([BET], [RESULT])[0]
    loss = card.grade_bets([{**BET, "payload": {**BET["payload"], "stake_kelly": 0.03}}],
                           [{**RESULT, "outcome": 0, "pnl": -1}])[0]
    push = card.grade_bets([BET], [{**RESULT, "outcome": None, "pnl": 0}])[0]
    record = card.record_summary([win, loss, push])
    assert (record["wins"], record["losses"], record["pushes"]) == (1, 1, 1)
    assert record["flat_roi"] == pytest.approx(0.2 / 3)
    assert record["kelly_roi"] == pytest.approx((0.024 - 0.03) / 0.07)


def test_grading_stops_before_writes_for_a_partial_week(monkeypatch):
    monkeypatch.setattr(grade, "_runs", lambda *_: pl.DataFrame([{"run_id": "original"}]))
    monkeypatch.setattr(grade, "read_sql", lambda *_: pl.DataFrame([
        GAME, {**GAME, "game_id": "missing", "total": None},
        {**GAME, "game_id": "unplayed", "result": None},
    ]))
    monkeypatch.setattr(grade.edge_mod, "run", lambda *_: pytest.fail("unexpected write"))
    with pytest.raises(RuntimeError, match="missing.*unplayed"):
        grade.run(2026, 15)


@pytest.fixture
def week(monkeypatch):
    cards = [BET, LINEUP]
    scores = {**ACTUALS, "p0": {"state": "dnp", "game_id": "g", "dk_pts": None}}
    written = []
    monkeypatch.setattr(slate_actuals, "index", lambda *_: scores)
    monkeypatch.setattr(card, "_persist_grades", lambda rows, **kwargs: written.extend(rows))

    def read(sql, params):
        if "from ops.agent_card" in sql:
            return pl.DataFrame(cards, infer_schema_length=None)
        if "from raw.schedules" in sql:
            return pl.DataFrame([GAME])
        if "from model.edges" in sql:
            edge = {"run_id": "original", "market_line_id": 42, "ref_id": "g",
                    "model_prob": 0.6, "market_prob": 0.5, "edge": 0.1}
            return pl.DataFrame([
                {**edge, "market_type": "spread", "side": "home", "price": 120, "kelly_fraction": 0.02},
                {**edge, "market_type": "total", "side": "over", "price": -110, "kelly_fraction": 0.03},
            ])
        if "from raw.market_lines" in sql:
            snap = {"id": 42, "game_id": "g", "captured_at": KICK - timedelta(hours=3),
                    "source": "nflverse", "spread_line": 3.5, "total_line": 41.5}
            return pl.DataFrame([
                snap, {**snap, "id": 43, "spread_line": 4.5, "captured_at": KICK - timedelta(minutes=5)},
                {**snap, "id": 44, "spread_line": 9.5, "captured_at": KICK},
            ])
        pytest.fail(sql)

    monkeypatch.setattr(db, "read_sql", read)
    monkeypatch.setattr(grade, "read_sql", read)
    return cards, scores, written


def test_week_settles_original_even_if_not_selected_by_raw_grader(week):
    cards, scores, written = week
    cards.append({**BET, "id": "rejected", "ref_key": "bet:g:total:over", "status": "withheld",
                  "payload": {**BET["payload"], "market_type": "total", "side": "over",
                              "line": 41.5, "price": -110, "stake_kelly": 0.03}})
    scores["other"] = {"state": "final", "game_id": "g", "dk_pts": 4}
    cards.append({**LINEUP, "id": "cut", "ref_key": "lineup:2", "status": "needs_human",
                  "payload": {**LINEUP["payload"], "player_ids": ["other", *PLAYERS[1:]]}})
    report = card.grade_week(2026, 15)
    assert {g["id"] for g in written} == {"c", "l"}
    assert report["graded"] == 2
    assert report["wins"] == report["n_bets"] == report["n_lineups"] == 1
    assert report["flat_roi"] == pytest.approx(1.2)
    assert report["mean_clv"] == 1
    assert report["baseline_n_bets"] == report["baseline_n_lineups"] == 2
    assert report["baseline_losses"] == 1
    assert report["baseline_flat_roi"] == pytest.approx(0.1)
    assert report["baseline_kelly_roi"] == pytest.approx((0.024 - 0.03) / 0.05)
    assert report["lineup_actual_mean"] == pytest.approx(90)
    assert report["baseline_lineup_actual_mean"] == pytest.approx(92)


@pytest.mark.parametrize("invalid", [None, {"state": "live", "dk_pts": 11.25},
                                     {"state": "final", "dk_pts": None}])
def test_missing_or_partial_slot_blocks_whole_card(week, invalid):
    _, scores, written = week
    if invalid is None:
        del scores["WAS_DST"]
    else:
        scores["WAS_DST"] = {**invalid, "game_id": "g"}
    with pytest.raises(RuntimeError, match="WAS_DST"):
        card.grade_week(2026, 15)
    assert written == []


@pytest.mark.parametrize("idx", [0, 1])
def test_postkickoff_publication_rejected_for_both_bets_and_lineups(week, idx):
    cards, _, written = week
    cards[idx] = {**cards[idx], "created_at": KICK}
    with pytest.raises(RuntimeError, match="kickoff"):
        card.grade_week(2026, 15)
    assert written == []


def test_future_quote_never_used_as_bet_and_no_partial_writes(week):
    cards, _, written = week
    cards[0] = {**BET, "created_at": KICK - timedelta(hours=4)}
    with pytest.raises(RuntimeError, match="unavailable at publication"):
        card.grade_week(2026, 15)
    assert written == []


def test_unavailable_sim_and_locked_slate_are_not_raw_candidates(week):
    cards, _, written = week
    cards[0] = {**BET, "run_created_at": KICK}
    with pytest.raises(RuntimeError, match="missing original sim"):
        card.grade_week(2026, 15)
    assert written == []
    cards[0] = BET
    cards[1] = {**LINEUP, "status": "withheld", "payload": {
        **LINEUP["payload"], "kickoff": (KICK - timedelta(hours=3)).isoformat(),
    }}
    report = card.grade_week(2026, 15)
    assert report["baseline_n_lineups"] == report["n_lineups"] == 0
    assert [g["id"] for g in written] == ["c"]


def test_weekly_grade_passes_card_summary_through_after_dfs(week, monkeypatch):
    from nfl_edge.priors import elo
    from nfl_edge.results import game_grades

    # No draw parquet left, but the original edge and every final score still exist.
    monkeypatch.setattr(grade, "_runs", lambda *_: pl.DataFrame([{"run_id": "original"}]))
    monkeypatch.setattr(grade, "_parquet_ok", lambda *_: False)
    monkeypatch.setattr(grade.dfs_grade, "run", lambda *a, **kw: {})
    monkeypatch.setattr(grade.prop_grade, "run", lambda *a, **kw: {})
    monkeypatch.setattr(elo, "write_week", lambda *_: {})
    monkeypatch.setattr(game_grades, "refresh_week", lambda *_: {})
    report = grade.run(2026, 15)
    assert report.n_rows == 0
    assert report.card["graded"] == 2
    assert report.card["baseline_wins"] == report.card["wins"] == 1
