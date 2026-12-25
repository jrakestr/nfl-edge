"""Live views: frozen line is at or before kickoff; latest can be after. Marked db."""
from __future__ import annotations

import psycopg
import pytest

pytestmark = pytest.mark.db


@pytest.fixture
def cur():
    from nfl_edge.db import conn

    try:
        with conn() as c:
            cur = c.cursor()
            try:
                cur.execute("select 1 from model.market_lines_frozen_at_kickoff limit 0")
            except psycopg.errors.UndefinedTable:
                pytest.skip("migration 0062 not applied")
            try:
                yield cur
            finally:
                c.rollback()
    except RuntimeError as e:
        pytest.skip(str(e))


def test_frozen_view_never_returns_a_post_kickoff_snapshot(cur):
    cur.execute(
        """
        select count(*)
        from model.market_lines_frozen_at_kickoff f
        join raw.schedules s using (game_id)
        where f.captured_at > (
          case
            when s.location = 'Neutral' then (s.gameday::timestamp at time zone 'America/New_York')
            when s.gametime is null or s.gametime = '' then ((s.gameday + time '23:59') at time zone 'America/New_York')
            else ((s.gameday::timestamp + s.gametime::time) at time zone 'America/New_York')
          end
        )
        """
    )
    assert cur.fetchone()[0] == 0


def test_latest_view_can_keep_a_post_kickoff_snapshot(cur):
    cur.execute(
        """
        select l.captured_at > (
          case
            when s.location = 'Neutral' then (s.gameday::timestamp at time zone 'America/New_York')
            when s.gametime is null or s.gametime = '' then ((s.gameday + time '23:59') at time zone 'America/New_York')
            else ((s.gameday::timestamp + s.gametime::time) at time zone 'America/New_York')
          end
        )
        from model.market_lines_latest l
        join raw.schedules s using (game_id)
        where s.game_id = '2026_16_HOU_PHI'
        """
    )
    row = cur.fetchone()
    if row is None:
        pytest.skip("HOU@PHI latest row missing")
    assert row[0] is True


def test_identity_update_is_rejected(cur):
    cur.execute("select 1 from pg_trigger where tgname = 'schedules_lock_identity'")
    if cur.fetchone() is None:
        pytest.skip("migration 0061 not applied")
    with pytest.raises(psycopg.Error, match="identity columns cannot be overwritten"):
        cur.execute(
            "update raw.schedules set home_team = 'XXX' where game_id = '2026_16_CIN_IND'"
        )
