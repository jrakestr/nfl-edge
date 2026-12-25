"""Week sync Saturday inactives fire 75 minutes before the 4:30 and 8:00 ET windows."""
from nfl_edge.config import ROOT


def test_week_sync_has_saturday_inactives_crons():
    text = (ROOT / ".github" / "workflows" / "week-sync.yml").read_text()
    assert 'cron: "15 20 * * 6"' in text
    assert 'cron: "45 23 * * 6"' in text
