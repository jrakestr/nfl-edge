"""Input ages. A recommendation is blocked until every gated kind is inside its window.

Game day means a kickoff within 4 hours (either side). Exactly at the threshold
the input is still fresh; one second past it is stale. A missing timestamp is stale.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .contracts import StaleFlag

# Minutes. Game day is the right-hand column of the EdgeStack table.
FRESHNESS_RULES: dict[str, dict[str, float]] = {
    "injuries": {"game_day": 15, "off": 6 * 60},
    "odds": {"game_day": 10, "off": 60},
    "depth_chart": {"game_day": 2 * 60, "off": 24 * 60},
}
GATED_KINDS = tuple(FRESHNESS_RULES)
GAME_DAY_WINDOW = timedelta(hours=4)


@dataclass(frozen=True)
class Snapshot:
    kind: str
    fetched_at: datetime | None
    dataset_id: str = ""


@dataclass(frozen=True)
class Kickoff:
    game_id: str
    at: datetime


def is_game_day(now: datetime, kickoffs: list[Kickoff]) -> bool:
    """True when any kickoff is within 4 hours of now, inclusive."""
    window = GAME_DAY_WINDOW.total_seconds()
    for kick in kickoffs:
        if abs((kick.at - now).total_seconds()) <= window:
            return True
    return False


def _threshold(kind: str, game_day: bool) -> float:
    rule = FRESHNESS_RULES[kind]
    return rule["game_day"] if game_day else rule["off"]


def check_freshness(
    snapshots: list[Snapshot],
    kickoffs: list[Kickoff],
    now: datetime,
    *,
    action: str = "blocked",
) -> list[StaleFlag]:
    """StaleFlag for each gated kind that is missing or older than its window.

    `action` is `blocked` on the deciding check and `revalidated` when the flag
    records a pull that was just attempted. Age equal to the threshold is fresh.
    """
    game_day = is_game_day(now, kickoffs)
    flags: list[StaleFlag] = []
    for kind in GATED_KINDS:
        matches = [s for s in snapshots if s.kind == kind]
        snap = matches[0] if len(matches) == 1 else None
        threshold = _threshold(kind, game_day)
        fetched = None if snap is None else snap.fetched_at
        if fetched is None:
            age = None
            stale = True
        else:
            age = (now - fetched).total_seconds() / 60.0
            stale = age < 0 or age > threshold
        if not stale:
            continue
        flags.append(StaleFlag(
            dataset_id=(snap.dataset_id if snap else "") or kind,
            kind=kind,
            age_min=age,
            threshold_min=threshold,
            action=action,
        ))
    return flags


def enforce(season: int, week: int, now: datetime | None = None) -> list[StaleFlag]:
    """Read ops.data_freshness and this week's kickoffs. Fail closed on a query error."""
    from datetime import UTC

    from ..db import read_sql

    now = now or datetime.now(UTC)
    stamps = read_sql(
        "select kind, fetched_at from ops.data_freshness where kind = any(%s)",
        (list(GATED_KINDS),),
    )
    snapshots = []
    if not stamps.is_empty():
        for row in stamps.iter_rows(named=True):
            snapshots.append(Snapshot(kind=row["kind"], fetched_at=row["fetched_at"]))
    games = read_sql(
        """
        select game_id,
               (gameday::timestamp + coalesce(nullif(btrim(gametime), '')::time, time '23:59'))
                 at time zone 'America/New_York' as kickoff
        from raw.schedules
        where season = %s and week = %s and coalesce(game_type, '') <> 'PRE'
        """,
        (season, week),
    )
    kickoffs = []
    if not games.is_empty():
        for row in games.iter_rows(named=True):
            kickoffs.append(Kickoff(game_id=row["game_id"], at=row["kickoff"]))
    return check_freshness(snapshots, kickoffs, now)
