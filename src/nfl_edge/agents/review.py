"""Card-specific Jev questions. The model judges the case, never computes a price."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from uuid import uuid4

from ..research.audit_questions import PINNED_JEV_MODEL, AuditQuestionSpec
from ..research.jev_client import (
    JEV_MAX_RUN_USD,
    JEV_USD_PER_INPUT_TOKEN,
    JevAuditError,
    JevClient,
    estimate_audit_cost,
)
from .card import _bet_key, _lineup_key
from .contracts import Basis, Claim
from .debate import Resolution, run_debate
from .history import topic_pack

CUT = 20
QUESTIONS = (
    AuditQuestionSpec(
        "support", "Selection", "noul",
        "Does `case` corroborate the proposed selection in `current`? Consider `elo`, "
        "`elo_updates`, `projections`, and counterarguments in `prior`. Use supplied facts only.",
        "The case provides direct evidence supporting this selection.",
        "The case contradicts the selection or gives it no support.",
    ),
    AuditQuestionSpec(
        "oppose", "Risk", "noul",
        "Does `case` give a concrete reason to reject `current`? Consider `results`, "
        "`residuals`, `jev`, `chalk`, and `prior`. Do not infer missing history.",
        "The evidence shows a material risk against the selection.",
        "The case gives no concrete reason to reject the selection.",
    ),
)


@dataclass
class Budget:
    client: JevClient | None = None
    remaining: int = 90
    usd: float = JEV_MAX_RUN_USD

    def score(self, state: dict) -> dict:
        est = estimate_audit_cost([state], QUESTIONS)
        if self.remaining <= 0 or self.usd < est.est_usd:
            raise JevAuditError("review budget exhausted")
        if self.client is None:
            try:
                self.client = JevClient()
            except RuntimeError:
                raise JevAuditError("Jev unavailable") from None
        self.remaining -= 1
        self.usd -= est.est_usd
        response = self.client.evaluate_player(state, QUESTIONS)
        self.usd -= max(0, response.input_tokens - est.est_input_tokens) * JEV_USD_PER_INPUT_TOKEN
        if response.model_resolved != PINNED_JEV_MODEL:
            raise JevAuditError("unexpected Jev model")
        return response.answers


def _case(pack: dict) -> tuple[str, str]:
    current = pack["current"]
    if "pick_label" in current:
        r = pack["results"]
        clv = "unavailable" if r["mean_clv"] is None else f"{r['mean_clv']:.2f}"
        return (
            (f"{current['pick_label']}: {current['edge']:.1%} sim edge. "
             f"Home Elo margin gap: {pack.get('elo_gap', 'unavailable')}."),
            (f"{current.get('gap') or 'Market disagreement'}. Similar graded picks: "
             f"{r['wins']} wins, {r['losses']} losses; mean CLV {clv}."),
        )
    flags = [f"{p['player_id']} {p['verdict']}" for p in pack["projections"]
             if p.get("verdict") in ("VETO", "FLAG")]
    adjusted = sum(p["adjusted"] for p in pack["projections"])
    return (
        (f"Main lineup {current['lineup_id']}: {adjusted:.2f} Adjusted points; "
         f"simulated ROI {current['sim_roi']:.1%}."),
        (f"Player warnings: {', '.join(flags) or 'none recorded'}. "
         f"{len(pack['chalk'])} repeat chalk tags; {len(pack['residuals'])} prior player grades."),
    )


def judge(pack: dict, basis: list[Basis], budget: Budget) -> tuple[Resolution, bool]:
    """Fan out both sides together, one call per round; only completed rounds may decide."""
    pro, con = _case(pack)
    answers = {}
    messages = []

    @dataclass
    class Side:
        name: str
        text: str

        def speak(self, round_n, prior, evidence):
            if round_n not in answers:
                state = {**evidence, "case": [pro, con],
                         "prior": [{"text": p.text, "confidence": p.confidence} for p in prior]}
                answers[round_n] = budget.score(state)
            confidence = answers[round_n][self.name]["value"]
            claim = Claim(self.text, "opinion", basis, confidence)
            messages.append(claim)
            return claim

    try:
        decision = run_debate(pro, [Side("support", "Keep. " + pro),
                                    Side("oppose", "Drop. " + con)],
                              pack, reject_agent="oppose")
        return decision, True
    except (JevAuditError, ValueError, TypeError) as exc:
        # A missing key, failed response or quota must not become a positive vote.
        if not messages:
            messages = [Claim(pro, "projection", basis, 1), Claim(con, "fact", basis, 1)]
            for fact in messages:
                fact.agent = "research"
        reason = str(exc) if str(exc) in ("review budget exhausted", "Jev unavailable") else "Jev review failed"
        return Resolution(str(uuid4()), "needs_human", None, reason, None, messages), False


def review_pool(run_id: str, bets: list[dict], lineups: list[dict], history: dict,
                budget: Budget | None = None) -> tuple[dict, set[str], list]:
    """Take the best 20 eligible simulated ROIs to review; a hard VETO always wins."""
    decisions, pending = {}, []
    fetched_at = datetime.now(UTC)
    budget = budget or Budget()
    vetoes = {pid for pid, p in history["players"].items() if p.get("verdict") == "VETO"}

    def review(item: dict, ref: str, *, veto=False):
        pack = item["evidence"]
        key = hashlib.sha256(json.dumps(
            [PINNED_JEV_MODEL, [asdict(q) for q in QUESTIONS], pack, veto],
            sort_keys=True, allow_nan=False,
        ).encode()).hexdigest()
        if key in history["cache"]:
            decisions[ref] = history["cache"][key]
            return
        basis = [
            Basis(f"sim:{run_id}", "db:model.sim_runs", item["sim_at"]),
            Basis(f"evidence:{ref}:{key}", "db:ops.agent_card.basis.evidence", fetched_at),
        ]
        if "market_line_id" in item:
            basis.append(Basis(f"line:{item['market_line_id']}", "db:raw.market_lines",
                               datetime.fromisoformat(item["captured_at"])))
        else:
            basis.append(Basis(ref, "db:model.dfs_lineups", item["built_at"]))
        resolution, complete = judge(pack, basis, budget)
        if veto:
            resolution.status, resolution.reason = "withheld", "Jev player veto overrides leverage"
            resolution.winner = None
        pending.append((resolution, item.get("game_id"), key if complete else None))
        decisions[ref] = {"debate_id": resolution.debate_id, "status": resolution.status,
                          "reason": resolution.reason, "confidence": resolution.confidence}

    for bet in bets:
        bet["evidence"] = topic_pack(history, bet, run_id)
        if bet.get("gap") and not bet["started"] and bet["checks_ok"]:
            review(bet, _bet_key(bet))
    accepted = 0
    for lineup in sorted(lineups, key=lambda x: (-x["sim_roi"], -x["proj_fpts"], x["lineup_id"])):
        if lineup.get("blocked"):
            continue
        players = [history["players"].get(pid) for pid in lineup["player_ids"]]
        if any(not p or p["adjusted"] is None for p in players):
            lineup["blocked"] = "Missing Adjusted projection"
            continue
        veto = vetoes.intersection(lineup["player_ids"])
        if veto and not any((history["players"][pid].get("leverage") or 0) > 0 for pid in veto):
            continue
        if not veto:
            if accepted >= CUT:
                lineup["blocked"] = "Outside the top 20 by simulated ROI"
                continue
            accepted += 1
        lineup["evidence"] = topic_pack(history, lineup, run_id)
        review(lineup, _lineup_key(lineup), veto=bool(veto))
    return decisions, vetoes, pending
