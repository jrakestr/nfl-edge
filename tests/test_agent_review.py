from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from nfl_edge.agents import card, evidence, orchestrator, review
from nfl_edge.agents.freshness import GATED_KINDS, Kickoff, Snapshot
from nfl_edge.dfs.validate import CLASSIC_SLOTS
from nfl_edge.research.jev_client import JevClient

NOW = datetime(2026, 12, 13, 17, tzinfo=UTC)
BET = {
    "game_id": "g", "market_type": "spread", "side": "home", "price": -110,
    "pick_label": "PHI +5.5", "line": 5.5, "edge": 0.08, "kelly_fraction": 0.02,
    "started": False, "checks_ok": True, "gap": "spread gap", "market_line_id": 42,
    "home_team": "PHI", "away_team": "WAS", "sim_at": NOW,
    "captured_at": NOW.isoformat(), "kickoff": (NOW + timedelta(hours=1)).isoformat(),
}
SLATE = [
    {"player_dk_id": str(i), "position": "WR" if slot == "FLEX" else slot, "salary": 5000,
     "player_id": f"p{i}", "name": f"player {i}", "team": "PHI" if i else "BAL",
     "game_info": "PHI@WAS 12/13/2026 01:00PM ET" if i else "BAL@PIT 12/13/2026 01:00PM ET"}
    for i, slot in enumerate(CLASSIC_SLOTS)
]
LINEUP = {
    "lineup_id": "1", "sim_at": NOW, "built_at": NOW, "sim_roi": 0.24, "proj_fpts": 100,
    "salary_used": 45000, "slots": CLASSIC_SLOTS, "kickoff": BET["kickoff"],
    "dk_ids": [p["player_dk_id"] for p in SLATE], "player_ids": [p["player_id"] for p in SLATE],
}


@pytest.fixture
def history():
    past = {"season": 2026, "week": 13, "game_id": "prior", "player_id": "p1"}
    pack = evidence.build_pack(
        season=2026, week=14, elo=[{**past, "team": "PHI", "rating": 2},
                                  {**past, "team": "WAS", "rating": -1}],
        elo_updates=[{**past, "home_team": "PHI", "away_team": "WAS"}],
        results=[{**past, "market_type": "spread", "side": "home", "outcome": 1, "clv": 1}],
        jev=[{**past, "verdict": "FLAG"}], residuals=[{**past, "residual": 2}], chalk=[past],
    )
    pack["players"] = {
        p["player_id"]: {**p, "game_id": "g", "sim": 10, "fp": 12, "adjusted": 11}
        for p in SLATE
    }
    return {**pack, "cache": {}}


class Judge:
    def __init__(self, *votes):
        self.votes = iter(votes)
        self.states = []

    def system_one(self, state, questions):
        assert set(questions) == {"support", "oppose"}
        self.states.append(state)
        pro, con = next(self.votes)
        return SimpleNamespace(model=review.PINNED_JEV_MODEL,
                               nouls={"support": {"noul": pro}, "oppose": {"noul": con}})

    def budget(self):
        return review.Budget(client=JevClient(sdk_client=self))


def test_debate_runs_after_phases_with_real_evidence_and_keeps_only_winners(history, tmp_path):
    judge = Judge((0.3, 0.8), (0.8, 0.3))
    bets, lineups = [BET.copy()], [LINEUP.copy()]
    calls = []

    def after():
        assert calls == ["lines", "dfs"]
        decisions, vetoes, pending = review.review_pool("sim", bets, lineups, history, judge.budget())
        return {"bets": bets, "lineups": lineups, "slate_rows": SLATE, "debates": decisions,
                    "veto_ids": vetoes, "resolutions": pending}

    report = orchestrator.execute(
        2026, 14, now=NOW, snapshots=[Snapshot(k, NOW) for k in GATED_KINDS],
        kickoffs=[Kickoff("g", NOW)], runner=lambda args: "ok", sim_run_id="sim",
        run_phases=calls.append, after_phases=after,
    )
    assert [item["status"] for item in report.items] == ["withheld", "published"]
    assert len(report.resolutions) == 2
    state = judge.states[0]
    assert state["elo_gap"] == 3 and state["results"]["mean_clv"] == 1
    assert all(state[k] for k in ("jev", "residuals", "chalk", "elo_updates", "projections"))
    assert "99.00 Adjusted" in judge.states[1]["case"][0]
    for item, (decision, _, key) in zip(report.items, report.resolutions, strict=True):
        assert item["basis"]["debate_id"] == decision.debate_id
        assert all(len(msg.basis) == 3 for msg in decision.messages)
        history["cache"][key] = {"status": decision.status, "debate_id": decision.debate_id}
    cached, _, pending = review.review_pool("sim", bets, lineups, history, Judge().budget())
    assert not pending and cached["lineup:1"]["status"] == "published"
    assert card.write_upload_csv(tmp_path / "picks.csv", report.items, SLATE) == 1


def test_tie_is_bounded_and_no_budget_never_votes(history):
    judge = Judge(*[(0.51, 0.5)] * 3)
    _, _, pending = review.review_pool("sim", [BET.copy()], [], history, judge.budget())
    resolution, _, key = pending[0]
    assert key and resolution.status == "needs_human" and len(resolution.messages) == 6
    assert [len(s["prior"]) for s in judge.states] == [0, 2, 4]
    _, _, pending = review.review_pool("sim", [BET.copy()], [], history, review.Budget(remaining=0))
    resolution, _, key = pending[0]
    assert not key and resolution.status == "needs_human"
    assert all(m.agent == "research" for m in resolution.messages)


def test_cut_hard_veto_and_missing_adjusted(history):
    lineups = [{**LINEUP, "lineup_id": str(n), "sim_roi": n / 100} for n in range(150)]
    decisions, _, _ = review.review_pool("sim", [], lineups, history, review.Budget(remaining=0))
    assert set(decisions) == {f"lineup:{n}" for n in range(130, 150)}
    assert sum(bool(row.get("blocked")) for row in lineups) == 130
    history["players"]["p1"].update(verdict="VETO", leverage=0.2)
    votes, vetoes, _ = review.review_pool("sim", [], [LINEUP.copy()], history, Judge((1, 0)).budget())
    assert vetoes == {"p1"} and votes["lineup:1"]["status"] == "withheld"
    history["players"]["p1"]["adjusted"] = None
    row = LINEUP.copy()
    review.review_pool("sim", [], [row], history, Judge().budget())
    assert row["blocked"] == "Missing Adjusted projection"


def test_expiry_during_review_suppresses_upload():
    times = iter([NOW, NOW + timedelta(minutes=11)])
    report = orchestrator.execute(
        2026, 14, now=NOW, snapshots=[], kickoffs=[], runner=lambda args: "ok",
        reload_inputs=lambda: ([Snapshot(k, NOW) for k in GATED_KINDS], [Kickoff("g", NOW)]),
        clock=lambda: next(times), bets=[BET], lineups=[LINEUP], slate_rows=SLATE,
    )
    assert report.status == "stale_inputs" and report.n_withheld == 2
    assert orchestrator._write_card_csv(report, 2026, 14) is None
