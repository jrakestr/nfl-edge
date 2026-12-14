"""Bounded debate. Three rounds, then a rule, never a guess.

Resolution order: fresher evidence, then confidence when the gap is at least 0.1,
otherwise needs_human. A claim whose basis is stale must be rebutted by a later
claim with fresher basis. An unrebutted stale claim is needs_human.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import uuid4

from .contracts import CLAIM_TYPES, Claim, ContractError

MAX_ROUNDS = 3
CONFIDENCE_GAP = 0.1


class Debater(Protocol):
    name: str

    def speak(self, round_n: int, prior: list[Claim], evidence: dict) -> Claim: ...


@dataclass
class Resolution:
    debate_id: str
    status: str  # published | withheld | needs_human
    winner: str | None
    reason: str
    confidence: float | None
    messages: list[Claim] = field(default_factory=list)


def _fetched(claim: Claim) -> datetime | None:
    times = [b.fetched_at for b in claim.basis]
    return max(times) if times else None


def _stale_ids(claim: Claim, stale_dataset_ids: set[str]) -> bool:
    if not stale_dataset_ids:
        return False
    return all(b.dataset_id in stale_dataset_ids for b in claim.basis)


def _rebutted(stale_claim: Claim, messages: list[Claim]) -> bool:
    anchor = _fetched(stale_claim)
    if anchor is None:
        return False
    for other in messages:
        if other is stale_claim:
            continue
        other_at = _fetched(other)
        if other_at is not None and other_at > anchor:
            return True
    return False


def resolve(messages: list[Claim], *, stale_dataset_ids: set[str] | None = None) -> tuple[str, str | None, str, float | None]:
    """Return status, winning text, reason, confidence. Does not call a model."""
    if not messages:
        return "needs_human", None, "no claims", None
    stale = stale_dataset_ids or set()
    for index, claim in enumerate(messages):
        if _stale_ids(claim, stale) and not _rebutted(claim, messages[index + 1:]):
            return "needs_human", None, "stale basis was not rebutted", None

    def freshness(claim: Claim) -> datetime:
        ts = _fetched(claim)
        if ts is not None:
            return ts
        return datetime.min.replace(tzinfo=messages[0].basis[0].fetched_at.tzinfo)

    # A repeated argument cannot be its own runner-up in a later round.
    positions = {}
    for msg in messages:
        positions[getattr(msg, "agent", msg.text)] = msg
    ranked = sorted(positions.values(), key=lambda m: (freshness(m), m.confidence), reverse=True)
    best = ranked[0]
    second = ranked[1] if len(ranked) > 1 else None
    if second is not None and freshness(best) > freshness(second):
        return "published", best.text, "fresher evidence", best.confidence
    if second is None or round(abs(best.confidence - second.confidence), 12) >= CONFIDENCE_GAP:
        top = best if second is None or best.confidence >= (second.confidence if second else 0) else second
        return "published", top.text, "higher confidence", top.confidence
    return "needs_human", None, "confidence within 0.1 and evidence is tied", None


def run_debate(
    topic: str,
    participants: list[Debater],
    evidence: dict | None = None,
    *,
    max_rounds: int = MAX_ROUNDS,
    stale_dataset_ids: set[str] | None = None,
    debate_id: str | None = None,
    reject_agent: str | None = None,
) -> Resolution:
    """Round-robin. Each message is a typed Claim with basis. Stops at max_rounds."""
    if max_rounds > MAX_ROUNDS:
        raise ContractError(f"debates are capped at {MAX_ROUNDS} rounds")
    if max_rounds < 1:
        raise ContractError("max_rounds must be at least 1")
    evidence = evidence or {}
    messages: list[Claim] = []
    for round_n in range(1, max_rounds + 1):
        for person in participants:
            claim = person.speak(round_n, messages, evidence)
            if claim.claim_type not in CLAIM_TYPES:
                raise ContractError("debate message must be a typed claim")
            if not claim.basis:
                raise ContractError(f"{person.name} spoke without basis")
            claim.round = round_n  # type: ignore[attr-defined]
            claim.agent = person.name  # type: ignore[attr-defined]
            messages.append(claim)
        status, winner, reason, confidence = resolve(messages, stale_dataset_ids=stale_dataset_ids)
        if status != "needs_human":
            break
    if winner and reject_agent and any(
        m.text == winner and m.agent == reject_agent for m in messages
    ):
        status = "withheld"
    # A published debate still names the topic so the card can show what was decided.
    if status == "published" and winner is None:
        status = "needs_human"
        reason = reason or "no winner"
    return Resolution(
        debate_id=debate_id or str(uuid4()),
        status=status,
        winner=winner,
        reason=f"{topic}: {reason}",
        confidence=confidence,
        messages=messages,
    )


def record_resolution(resolution: Resolution, *, season: int, week: int, game_id: str | None,
                      run_id: str | None, actor: str = "orchestrator", cursor=None,
                      cache_key: str | None = None) -> None:
    """Persist messages and one event_log row. Import of the DB stays inside the call."""
    import json

    from ..db import conn
    from .workspace import log_event

    if cursor is None:
        with conn() as c, c.cursor() as cur:
            return record_resolution(resolution, season=season, week=week, game_id=game_id,
                                     run_id=run_id, actor=actor, cursor=cur, cache_key=cache_key)
    for claim in resolution.messages:
        rnd = int(getattr(claim, "round", 1) or 1)
        rnd = min(MAX_ROUNDS, max(1, rnd))
        cursor.execute(
            """
            insert into ops.debate_messages
              (debate_id, agent, claim_type, content, basis, confidence, round)
            values (%s::uuid, %s, %s, %s, %s::jsonb, %s, %s)
            """,
            (
                resolution.debate_id,
                getattr(claim, "agent", "debater"),
                claim.claim_type,
                claim.text,
                json.dumps(claim.model_dump()["basis"]),
                claim.confidence,
                rnd,
            ),
        )
    log_event(
        actor=actor,
        type="debate_resolved",
        reason=resolution.reason,
        before={"topic_open": True},
        after={"status": resolution.status, "winner": resolution.winner,
               "confidence": resolution.confidence, "cache_key": cache_key},
        run_id=run_id,
        season=season,
        week=week,
        game_id=game_id,
        debate_id=resolution.debate_id,
        dataset_refs=[b.dataset_id for c in resolution.messages for b in c.basis],
        cursor=cursor,
    )
