from datetime import UTC, datetime, timedelta

import polars as pl
import pytest

from nfl_edge.agents import freshness
from nfl_edge.ingest import context


def test_ambiguous_or_future_input_does_not_clear_gate():
    now = datetime.now(UTC)
    stamps = [freshness.Snapshot(k, now) for k in freshness.GATED_KINDS]
    stamps.append(freshness.Snapshot("odds", now))
    stamps[0] = freshness.Snapshot("injuries", now + timedelta(seconds=1))
    flags = freshness.check_freshness(stamps, [], now)
    assert {f.kind for f in flags} == {"injuries", "odds"}


def test_only_complete_newest_publication_can_refresh_depth(monkeypatch):
    rows = [{"team": str(i), "gsis_id": str(i), "pos_grp": "QB", "pos_abb": "QB",
             "pos_rank": 1, "player_name": str(i), "dt": "2026-12-12T17:00:00Z"}
            for i in range(32)]
    data = rows + [{**r, "dt": "2026-12-13T17:00:00Z"} for r in rows]
    monkeypatch.setattr(context.nfl, "load_depth_charts", lambda seasons: pl.DataFrame(data))
    snapshot = context.latest_depth_snapshot(2026)
    assert snapshot.height == 32
    assert snapshot["dt"].unique().to_list() == [datetime(2026, 12, 13, 17, tzinfo=UTC)]
    data.pop()
    with pytest.raises(ValueError, match="missing"):
        context.latest_depth_snapshot(2026)
