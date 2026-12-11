"""Agent I/O shapes. Validated dataclasses are the schema.

pydantic is not a project dependency. `model_validate` / `model_dump` are the
same calls a pydantic model would expose, so every agent boundary checks types.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

INTENTS = ("nfl_update", "bet_analysis", "prop_lines", "dfs_lineups", "summary")
RESPONSE_STATUSES = ("ok", "partial", "stale_inputs", "error")
CLAIM_TYPES = ("fact", "projection", "opinion")
STALE_ACTIONS = ("revalidated", "blocked", "warned")


class ContractError(ValueError):
    """A payload failed the contract. The message names the field."""


def _aware(ts: datetime, field_name: str) -> datetime:
    if not isinstance(ts, datetime) or ts.tzinfo is None:
        raise ContractError(f"{field_name} must be a timezone-aware datetime")
    return ts


def _confidence(value: float, field_name: str = "confidence") -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as e:
        raise ContractError(f"{field_name} must be a number from 0 to 1") from e
    if not 0.0 <= number <= 1.0:
        raise ContractError(f"{field_name} must be from 0 to 1")
    return number


@dataclass
class Basis:
    dataset_id: str
    source_url: str
    fetched_at: datetime

    def __post_init__(self) -> None:
        if not str(self.dataset_id).strip():
            raise ContractError("basis.dataset_id is required")
        if not str(self.source_url).strip():
            raise ContractError("basis.source_url is required")
        self.fetched_at = _aware(self.fetched_at, "basis.fetched_at")

    @classmethod
    def model_validate(cls, data: dict[str, Any]) -> Basis:
        fetched = data.get("fetched_at")
        if isinstance(fetched, str):
            fetched = datetime.fromisoformat(fetched)
        return cls(
            dataset_id=str(data.get("dataset_id") or ""),
            source_url=str(data.get("source_url") or ""),
            fetched_at=fetched,
        )


@dataclass
class Claim:
    text: str
    claim_type: str
    basis: list[Basis]
    confidence: float
    value: float | None = None

    def __post_init__(self) -> None:
        if not str(self.text).strip():
            raise ContractError("claim text is required")
        if self.claim_type not in CLAIM_TYPES:
            raise ContractError(f"claim_type must be one of {CLAIM_TYPES}")
        if not self.basis:
            raise ContractError("every claim needs basis")
        self.confidence = _confidence(self.confidence)
        parsed: list[Basis] = []
        for item in self.basis:
            parsed.append(item if isinstance(item, Basis) else Basis.model_validate(item))
        self.basis = parsed

    @classmethod
    def model_validate(cls, data: dict[str, Any]) -> Claim:
        return cls(
            text=str(data.get("text") or ""),
            claim_type=str(data.get("claim_type") or data.get("type") or ""),
            basis=list(data.get("basis") or []),
            confidence=data.get("confidence", -1),
            value=data.get("value"),
        )

    def model_dump(self) -> dict[str, Any]:
        out = asdict(self)
        for item in out["basis"]:
            item["fetched_at"] = item["fetched_at"].isoformat()
        return out


@dataclass
class StaleFlag:
    dataset_id: str
    kind: str
    age_min: float | None
    threshold_min: float
    action: str

    def __post_init__(self) -> None:
        if not self.kind:
            raise ContractError("stale flag kind is required")
        if self.action not in STALE_ACTIONS:
            raise ContractError(f"stale action must be one of {STALE_ACTIONS}")
        self.threshold_min = float(self.threshold_min)
        if self.age_min is not None:
            self.age_min = float(self.age_min)

    def model_dump(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Scope:
    week: int
    season: int
    game_ids: list[str] = field(default_factory=list)
    slate_id: str | None = None
    player_ids: list[str] = field(default_factory=list)


@dataclass
class Constraints:
    max_lineups: int | None = None
    salary_cap: int | None = None
    site: str | None = None

    def __post_init__(self) -> None:
        if self.site is not None and self.site not in ("DK", "FD"):
            raise ContractError("site must be DK or FD")


@dataclass
class AgentRequest:
    request_id: str
    run_id: str
    from_agent: str
    to: str
    intent: str
    scope: Scope
    require_fresh_within_min: int
    deadline: datetime
    constraints: Constraints | None = None

    def __post_init__(self) -> None:
        if not self.request_id or not self.run_id:
            raise ContractError("request_id and run_id are required")
        if self.intent not in INTENTS:
            raise ContractError(f"intent must be one of {INTENTS}")
        if not isinstance(self.scope, Scope):
            raise ContractError("scope must be a Scope")
        self.deadline = _aware(self.deadline, "deadline")
        self.require_fresh_within_min = int(self.require_fresh_within_min)

    @classmethod
    def model_validate(cls, data: dict[str, Any]) -> AgentRequest:
        scope = data.get("scope") or {}
        if isinstance(scope, Scope):
            parsed_scope = scope
        else:
            parsed_scope = Scope(
                week=int(scope["week"]),
                season=int(scope["season"]),
                game_ids=list(scope.get("game_ids") or []),
                slate_id=scope.get("slate_id"),
                player_ids=list(scope.get("player_ids") or []),
            )
        raw_c = data.get("constraints")
        constraints = raw_c if isinstance(raw_c, Constraints) or raw_c is None else Constraints(
            max_lineups=raw_c.get("max_lineups"),
            salary_cap=raw_c.get("salary_cap"),
            site=raw_c.get("site"),
        )
        deadline = data.get("deadline")
        if isinstance(deadline, str):
            deadline = datetime.fromisoformat(deadline)
        return cls(
            request_id=str(data.get("request_id") or ""),
            run_id=str(data.get("run_id") or ""),
            from_agent=str(data.get("from") or data.get("from_agent") or ""),
            to=str(data.get("to") or ""),
            intent=str(data.get("intent") or ""),
            scope=parsed_scope,
            require_fresh_within_min=int(data.get("require_fresh_within_min") or 0),
            deadline=deadline,
            constraints=constraints,
        )


@dataclass
class AgentResponse:
    request_id: str
    from_agent: str
    status: str
    facts: list[Claim] = field(default_factory=list)
    projections: list[Claim] = field(default_factory=list)
    opinions: list[Claim] = field(default_factory=list)
    outputs_written: list[str] = field(default_factory=list)
    stale_flags: list[StaleFlag] = field(default_factory=list)
    confidence: float = 0.0
    generated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.status not in RESPONSE_STATUSES:
            raise ContractError(f"status must be one of {RESPONSE_STATUSES}")
        self.confidence = _confidence(self.confidence)
        if self.generated_at is not None:
            self.generated_at = _aware(self.generated_at, "generated_at")

        def _claims(items: list, expected: str) -> list[Claim]:
            out = []
            for item in items:
                claim = item if isinstance(item, Claim) else Claim.model_validate(item)
                if claim.claim_type != expected:
                    raise ContractError(f"{expected} list held a {claim.claim_type}")
                out.append(claim)
            return out

        self.facts = _claims(self.facts, "fact")
        self.projections = _claims(self.projections, "projection")
        self.opinions = _claims(self.opinions, "opinion")
        self.stale_flags = [
            f if isinstance(f, StaleFlag) else StaleFlag(**f) for f in self.stale_flags
        ]

    def model_dump(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "from": self.from_agent,
            "status": self.status,
            "facts": [c.model_dump() for c in self.facts],
            "projections": [c.model_dump() for c in self.projections],
            "opinions": [c.model_dump() for c in self.opinions],
            "outputs_written": list(self.outputs_written),
            "stale_flags": [f.model_dump() for f in self.stale_flags],
            "confidence": self.confidence,
            "generated_at": None if self.generated_at is None else self.generated_at.isoformat(),
        }
