"""Frozen board lines stay at kickoff; latest keeps the true newest snapshot."""
from nfl_edge.config import ROOT


def test_identity_lock_migration_blocks_schedule_identity():
    sql = (ROOT / "db" / "migrations" / "0061_schedules_identity_lock.sql").read_text().lower()
    for col in ("game_id", "home_team", "away_team", "stadium"):
        assert col in sql
    assert "cannot be overwritten" in sql


def test_frozen_view_migration_uses_kickoff_cutoff_and_restores_latest():
    sql = (ROOT / "db" / "migrations" / "0062_market_lines_frozen_at_kickoff.sql").read_text()
    latest, frozen = sql.split("create or replace view model.market_lines_frozen_at_kickoff", 1)
    assert "create or replace view model.market_lines_latest" in latest
    assert "captured_at <=" not in latest.split("create or replace view model.market_lines_latest", 1)[1]
    assert "m.captured_at <= k.kickoff" in frozen
