"""EdgeStack coordination. No database and no live model calls."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nfl_edge.agents import card, contracts, debate, evidence, freshness, leverage, orchestrator
from nfl_edge.agents.contracts import Basis, Claim, ContractError
from nfl_edge.agents.freshness import Kickoff, Snapshot
from nfl_edge.agents.workspace import CLAIM_SQL, LEASE_MINUTES

NOW = datetime(2026, 12, 13, 18, 0, tzinfo=UTC)
T0 = datetime(2026, 12, 13, 17, 50, tzinfo=UTC)


def _basis(at: datetime, dataset: str = "odds") -> Basis:
    return Basis(dataset_id=dataset, source_url=f"db:{dataset}", fetched_at=at)


def _claim(text: str, at: datetime, confidence: float, kind: str = "opinion",
           dataset: str = "odds") -> Claim:
    return Claim(text=text, claim_type=kind, basis=[_basis(at, dataset)], confidence=confidence)


class _Scripted:
    def __init__(self, name: str, claims: list[Claim]):
        self.name = name
        self.claims = list(claims)
        self.calls = 0

    def speak(self, round_n, prior, evidence_pack):
        self.calls += 1
        claim = self.claims.pop(0)
        assert evidence_pack is not None
        return claim


def test_claim_requires_basis_and_a_typed_bucket():
    with pytest.raises(ContractError, match="basis"):
        Claim(text="PHI +5.5", claim_type="opinion", basis=[], confidence=0.6)
    with pytest.raises(ContractError, match="claim_type"):
        Claim(text="PHI +5.5", claim_type="hunch", basis=[_basis(T0)], confidence=0.6)
    response = contracts.AgentResponse(
        request_id="r", from_agent="orchestrator", status="stale_inputs",
        stale_flags=[contracts.StaleFlag("odds", "odds", 20, 10, "blocked")],
        confidence=0, generated_at=NOW,
    )
    dumped = response.model_dump()
    assert dumped["status"] == "stale_inputs"
    assert dumped["stale_flags"][0]["kind"] == "odds"


def test_request_rejects_an_unknown_intent():
    with pytest.raises(ContractError, match="intent"):
        contracts.AgentRequest.model_validate({
            "request_id": "1", "run_id": "2", "from": "orchestrator", "to": "research",
            "intent": "guess", "scope": {"week": 14, "season": 2026},
            "require_fresh_within_min": 10, "deadline": NOW.isoformat(),
        })


def test_freshness_boundary_is_exact_and_tighter_on_game_day():
    kick = [Kickoff("g", NOW + timedelta(hours=4))]
    assert freshness.is_game_day(NOW, kick)
    assert not freshness.is_game_day(NOW, [Kickoff("g", NOW + timedelta(hours=4, seconds=1))])

    def snaps(age_min: float) -> list[Snapshot]:
        at = NOW - timedelta(minutes=age_min)
        return [Snapshot(k, at, k) for k in freshness.GATED_KINDS]

    # Exactly the game-day odds limit (10 min) is fresh. One second past is not.
    assert [f.kind for f in freshness.check_freshness(snaps(10), kick, NOW)] == []
    stale = freshness.check_freshness(snaps(10 + 1 / 60), kick, NOW)
    assert any(f.kind == "odds" and f.action == "blocked" for f in stale)

    off = [Kickoff("g", NOW + timedelta(days=2))]
    # 61 minutes is stale off a game day (60 min window). 60 is fresh.
    assert [f.kind for f in freshness.check_freshness(snaps(60), off, NOW)] == []
    assert any(f.kind == "odds" for f in freshness.check_freshness(snaps(61), off, NOW))

    missing = freshness.check_freshness([], kick, NOW)
    assert {f.kind for f in missing} == set(freshness.GATED_KINDS)
    assert all(f.age_min is None for f in missing)


def test_game_day_scenario_blocks_20_minute_odds_and_injuries():
    kick = [Kickoff("2026_14_PHI_WAS", NOW + timedelta(hours=2))]
    snaps = [
        Snapshot("odds", NOW - timedelta(minutes=20), "odds"),
        Snapshot("injuries", NOW - timedelta(minutes=20), "injuries"),
        Snapshot("depth_chart", NOW - timedelta(minutes=30), "depth_chart"),
    ]
    flags = freshness.check_freshness(snaps, kick, NOW)
    by_kind = {f.kind: f for f in flags}
    assert by_kind["odds"].threshold_min == 10
    assert by_kind["odds"].age_min == pytest.approx(20)
    assert by_kind["injuries"].threshold_min == 15
    assert "depth_chart" not in by_kind


def test_claim_sql_locks_a_row_for_ten_minutes():
    assert "for update skip locked" in CLAIM_SQL.lower()
    assert "10 minutes" in CLAIM_SQL
    assert LEASE_MINUTES == 10


def test_evidence_pack_is_as_of_and_adjusted_is_half():
    pack = evidence.build_pack(
        season=2026, week=14,
        elo=[{"team": "PHI", "season": 2026, "week": 13, "rating": 3.2,
              "fetched_at": T0, "source_url": "db:team_elo"}],
        elo_updates=[{"game_id": "2026_14_PHI_WAS", "season": 2026, "week": 14}],
        projections=[
            {"player_id": "p", "season": 2026, "week": 13, "sim": 18.0, "fp": 14.0,
             "fetched_at": T0, "source_url": "db:proj"},
            {"player_id": "q", "season": 2026, "week": 13, "sim": 10.0, "fp": None,
             "fetched_at": T0, "source_url": "db:proj"},
        ],
        results=[{"game_id": "old", "season": 2026, "week": 8, "pnl": 0.9,
                  "fetched_at": T0, "source_url": "db:results"}],
        residuals=[{"player_id": "p", "season": 2026, "week": 12, "residual": -2.1,
                    "fetched_at": T0, "source_url": "db:player_proj_actual"}],
        jev=[{"player_id": "p", "season": 2026, "week": 13, "verdict": "FLAG",
              "fetched_at": T0, "source_url": "db:jev"}],
        chalk=[{"player_id": "p", "season": 2026, "week": 6, "fetched_at": T0,
                "source_url": "db:chalk"}],
    )
    assert pack["dropped"]
    assert "week=14" in pack["dropped"][0]
    assert pack["projections"][0]["adjusted"] == 16.0
    assert pack["projections"][1]["adjusted"] is None
    basis = evidence.basis_from_pack(pack, "elo", "results")
    assert basis and all(b["source_url"] and b["fetched_at"] for b in basis)


def test_debate_fresher_evidence_beats_confidence():
    older = _claim("fade PHI", T0, 0.95)
    newer = _claim("back PHI", T0 + timedelta(minutes=30), 0.4)
    a, b = _Scripted("a", [older]), _Scripted("b", [newer])
    result = debate.run_debate("PHI spread", [a, b], evidence={"elo": []}, max_rounds=1)
    assert result.status == "published"
    assert result.winner == "back PHI"
    assert "fresher" in result.reason
    assert a.calls == 1 and getattr(newer, "round", None) == 1


def test_debate_ties_under_a_tenth_become_needs_human():
    left = _claim("over", T0, 0.62)
    right = _claim("under", T0, 0.70)
    result = debate.run_debate(
        "total", [_Scripted("a", [left]), _Scripted("b", [right])], max_rounds=1,
    )
    assert result.status == "needs_human"
    assert result.winner is None


def test_debate_higher_confidence_wins_when_evidence_matches():
    left = _claim("over", T0, 0.40)
    right = _claim("under", T0, 0.80)
    result = debate.run_debate(
        "total", [_Scripted("a", [left]), _Scripted("b", [right])], max_rounds=1,
    )
    assert result.status == "published"
    assert result.winner == "under"


def test_debate_caps_at_three_rounds_and_demands_a_rebuttal_of_stale_basis():
    with pytest.raises(ContractError, match="capped"):
        debate.run_debate("x", [], max_rounds=4)
    stale = _claim("old injury read", T0, 0.9, dataset="injuries")
    same = _claim("agreed", T0, 0.5, dataset="injuries")
    result = debate.run_debate(
        "injury",
        [_Scripted("a", [stale]), _Scripted("b", [same])],
        max_rounds=1,
        stale_dataset_ids={"injuries"},
    )
    assert result.status == "needs_human"
    assert "stale" in result.reason
    fresh = _claim("new status", T0 + timedelta(minutes=5), 0.55, dataset="injuries-new")
    rebutted = debate.run_debate(
        "injury",
        [_Scripted("a", [stale]), _Scripted("b", [fresh])],
        max_rounds=1,
        stale_dataset_ids={"injuries"},
    )
    assert rebutted.status == "published"


def test_stale_run_revalidates_once_then_withholds():
    calls: list[list[str]] = []

    def runner(args: list[str]) -> str:
        calls.append(args)
        return "ok"

    kick = [Kickoff("g", NOW + timedelta(hours=1))]
    snaps = [Snapshot(k, NOW - timedelta(minutes=20), k) for k in freshness.GATED_KINDS]
    bets = [{
        "game_id": "g", "market_type": "spread", "side": "away", "edge": 0.05,
        "line": 5.5, "kelly_fraction": 0.02, "pick_label": "PHI +5.5", "checks_ok": True,
    }]
    report = orchestrator.execute(
        2026, 14, now=NOW, snapshots=snaps, kickoffs=kick, runner=runner,
        bets=bets, run_phases=lambda name: calls.append([name]) or "ran",
    )
    assert report.status == "stale_inputs"
    assert report.revalidated
    odds_pulls = [c for c in calls if c[:2] == ["ingest", "odds-api"]]
    assert len(odds_pulls) == 2
    assert report.phases == []
    assert report.items[0]["status"] == "withheld"
    assert "stale" in report.items[0]["reason"]
    assert {f.kind for f in report.flags} >= {"odds", "injuries"}


def test_flip_from_a_published_pick_to_withheld_is_an_event():
    previous = [{
        "ref_key": "bet:2026_14_PHI_WAS:spread:away",
        "status": "published",
        "game_id": "2026_14_PHI_WAS",
        "payload": {"pick_label": "PHI +5.5", "edge": 0.08},
    }]
    kick = [Kickoff("2026_14_PHI_WAS", NOW + timedelta(days=3))]
    snaps = [Snapshot(k, NOW - timedelta(minutes=5), k) for k in freshness.GATED_KINDS]
    calls: list[list[str]] = []
    report = orchestrator.execute(
        2026, 14, now=NOW, snapshots=snaps, kickoffs=kick,
        runner=lambda args: calls.append(args) or "ok",
        bets=[{
            "game_id": "2026_14_PHI_WAS", "market_type": "spread", "side": "away",
            "edge": 0.08, "line": 5.5, "kelly_fraction": 0.02, "pick_label": "PHI +5.5",
            "checks_ok": False, "check_reason": "Hurts OUT",
        }],
        previous_items=previous,
        run_phases=lambda name: "ok",
    )
    assert report.status == "ok"
    assert report.items[0]["status"] == "withheld"
    assert report.events
    event = report.events[0]
    assert event["before"]["payload"]["pick_label"] == "PHI +5.5"
    assert event["after"]["status"] == "withheld"
    assert "Hurts" in event["reason"]


def test_started_and_failed_checks_withhold_and_the_label_comes_from_the_line():
    started = card.annotate_bet({
        "game_id": "g", "market_type": "spread", "side": "away", "edge": 0.08,
        "spread_line": 5.5, "home_team": "WAS", "away_team": "PHI",
        "gameday": "2026-12-13", "started": True, "checks_ok": True,
    })
    assert started["pick_label"] == "PHI +5.5"
    held = card.build_items(bets=[started], lineups=[], slate_rows=[])
    assert held[0]["status"] == "withheld"
    assert held[0]["reason"] == "game already started"
    assert held[0]["payload"]["pick_label"] == "PHI +5.5"

    failed = card.annotate_bet({
        "game_id": "g", "market_type": "spread", "side": "home", "edge": 0.08,
        "spread_line": 5.5, "home_team": "WAS", "away_team": "PHI",
        "gameday": "2026-12-13", "started": False, "checks_ok": False,
        "check_reason": "usage invariant",
    })
    withheld = card.build_items(bets=[failed], lineups=[], slate_rows=[])
    assert withheld[0]["status"] == "withheld"
    assert withheld[0]["reason"] == "usage invariant"
    assert withheld[0]["payload"]["pick_label"] == "WAS -5.5"

    missing = card.annotate_bet({
        "game_id": "g", "market_type": "moneyline", "side": "home", "edge": 0.05,
        "home_team": "WAS", "away_team": "PHI",
    })
    assert missing["started"] is True
    assert missing["pick_label"] == "WAS ML"


def test_a_pick_that_leaves_the_card_is_superseded_and_logged_once():
    live = [
        {"id": "old", "ref_key": "bet:g:spread:away"},
        {"id": "stay", "ref_key": "bet:g:total:over"},
    ]
    assert card.ids_to_supersede(live, [{"ref_key": "bet:g:total:over"}]) == ["old"]
    previous = [{
        "ref_key": "bet:g:spread:away", "status": "published", "game_id": "g",
        "payload": {"pick_label": "PHI +5.5"},
    }]
    snaps = [Snapshot(k, NOW - timedelta(minutes=5), k) for k in freshness.GATED_KINDS]
    report = orchestrator.execute(
        2026, 14, now=NOW, snapshots=snaps,
        kickoffs=[Kickoff("g", NOW + timedelta(days=2))],
        runner=lambda args: "ok", bets=[], previous_items=previous, run_phases=lambda name: "ok",
    )
    assert report.items == []
    assert report.events[0]["reason"] == "published pick left the card"


def test_card_publishes_edge_and_withholds_a_veto_and_a_tied_debate(tmp_path: Path):
    bets = [
        {"game_id": "g1", "market_type": "spread", "side": "home", "edge": 0.04,
         "market_line_id": 42,
         "line": -3.5, "kelly_fraction": 0.01, "price": -110, "checks_ok": True,
         "pick_label": "WAS -3.5"},
        {"game_id": "g2", "market_type": "total", "side": "over", "edge": 0.02,
         "line": 44.5, "checks_ok": True, "pick_label": "over 44.5"},
    ]
    debates = {"g1": {"status": "needs_human", "reason": "spread gap", "debate_id": "d1"}}
    slate = [{
        "player_dk_id": "1", "name": "QB", "position": "QB", "roster_position": "QB",
        "team": "AAA", "salary": 8000, "game_info": "AAA@BBB 01/01/2026 01:00PM ET",
    }]
    lineup = {
        "lineup_id": "L1", "dk_ids": ["9"], "slots": ["QB"], "salary_used": 5000,
        "player_ids": ["veto-me"],
    }
    items = card.build_items(
        bets=bets, lineups=[lineup], slate_rows=slate, debate_by_ref=debates,
        veto_ids={"9"}, run_id="run",
    )
    by_ref = {i["ref_key"]: i for i in items}
    assert by_ref["bet:g1:spread:home"]["status"] == "needs_human"
    assert by_ref["bet:g1:spread:home"]["payload"]["stake_flat"] == 1.0
    assert "bet:g2:total:over" not in by_ref
    assert by_ref["lineup:L1"]["status"] == "withheld"
    assert "veto" in by_ref["lineup:L1"]["reason"]

    graded = card.grade_bets(
        [{**by_ref["bet:g1:spread:home"], "id": "c1", "status": "published"}],
        [{"ref_id": "g1", "market_type": "spread", "side": "home", "outcome": 1,
          "run_id": "run", "market_line_id": 42, "predated_kickoff": True,
          "line": 3.5, "price": -110,
          "pnl": 0.91, "clv_points": 0.5, "is_last_snapshot": True}],
    )
    summary = card.record_summary(graded, baseline_pnl=[-1.0, 1.0])
    assert summary["wins"] == 1
    assert summary["flat_roi"] == pytest.approx(0.91)
    assert summary["baseline_flat_roi"] == pytest.approx(0.0)
    path = tmp_path / "dk_upload_2026_14_main_abcd1234_card.csv"
    assert card.write_upload_csv(path, [], slate) == 0
    assert path.read_text().splitlines()[0].startswith("QB,RB,RB")


def test_leverage_modes_diverge_and_cash_is_the_raw_projection():
    cash = leverage.leveraged_points(20, 14, 5000, 0.4, leverage.LAMBDAS["cash"])
    gpp = leverage.leveraged_points(20, 14, 5000, 0.4, leverage.LAMBDAS["gpp"])
    balanced = leverage.leveraged_points(20, 14, 5000, 0.4, leverage.LAMBDAS["balanced"])
    assert cash == 20
    assert gpp > balanced > cash
    assert leverage.leveraged_points(10, 10, 0, 0.2, 1) is None


def test_sim_and_priors_do_not_read_the_coordination_tables():
    root = Path(__file__).resolve().parents[1] / "src" / "nfl_edge"
    forbidden = ("ops.agent_card", "ops.event_log", "ops.debate_messages", "ops.data_freshness")
    for folder in ("sim", "priors"):
        for path in (root / folder).rglob("*.py"):
            text = path.read_text()
            for token in forbidden:
                assert token not in text, f"{path} references {token}"
