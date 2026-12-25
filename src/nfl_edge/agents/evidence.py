"""As-of evidence for a debate. Read-only. Week W sees only earlier weeks.

Nothing here is written back into sim or priors. Undated rows are dropped and named.
"""
from __future__ import annotations

from typing import Any


def _earlier(row: dict, season: int, week: int) -> bool:
    s, w = row.get("season"), row.get("week")
    if s is None or w is None:
        return False
    return int(s) < season or (int(s) == season and int(w) < week)


def _split(rows: list[dict] | None, season: int, week: int) -> tuple[list[dict], list[str]]:
    kept, dropped = [], []
    for row in rows or []:
        if _earlier(row, season, week):
            kept.append(row)
        else:
            label = row.get("game_id") or row.get("player_id") or row.get("team") or "row"
            dropped.append(f"{label} season={row.get('season')} week={row.get('week')}")
    return kept, dropped


def _adjusted(proj: dict) -> float | None:
    sim, fp = proj.get("sim"), proj.get("fp")
    if sim is None or fp is None:
        return None
    return (float(sim) + float(fp)) / 2.0


def build_pack(
    *,
    season: int,
    week: int,
    elo: list[dict] | None = None,
    elo_updates: list[dict] | None = None,
    projections: list[dict] | None = None,
    results: list[dict] | None = None,
    residuals: list[dict] | None = None,
    jev: list[dict] | None = None,
    chalk: list[dict] | None = None,
) -> dict[str, Any]:
    """Shape the pack a debate may cite. Rows from week W or later are listed under dropped."""
    groups = {
        "elo": elo,
        "elo_updates": elo_updates,
        "projections": projections,
        "results": results,
        "residuals": residuals,
        "jev": jev,
        "chalk": chalk,
    }
    pack: dict[str, Any] = {"season": season, "week": week, "dropped": []}
    for name, rows in groups.items():
        kept, dropped = _split(rows, season, week)
        pack[name] = kept
        pack["dropped"].extend(f"{name}: {d}" for d in dropped)
    shaped = []
    for proj in pack["projections"]:
        item = dict(proj)
        item["adjusted"] = _adjusted(proj)
        shaped.append(item)
    pack["projections"] = shaped
    return pack


def basis_from_pack(pack: dict, *keys: str) -> list[dict]:
    """One basis entry per kept row in the named groups. dataset_id is the row's id or a label."""
    out = []
    for key in keys:
        for row in pack.get(key) or []:
            fetched = row.get("fetched_at") or row.get("graded_at") or row.get("created_at")
            if fetched is None:
                continue
            out.append({
                "dataset_id": str(row.get("dataset_id") or row.get("id") or f"{key}:{row.get('game_id') or row.get('player_id') or row.get('team')}"),
                "source_url": str(row.get("source_url") or f"db:{key}"),
                "fetched_at": fetched,
            })
    return out
