from datetime import datetime, timezone
import csv
import json

import pytest

from nhl_research import nhl_api
from nhl_research.nhl_api import NHLResponseError, fetch_play_by_play_observation
from nhl_research import roster_spot_capture


def test_play_by_play_observation_accepts_roster_spots(monkeypatch):
    payload = {"id": 2026020001, "plays": [], "rosterSpots": [{"playerId": 8470001}]}
    monkeypatch.setattr(nhl_api, "fetch_json", lambda url: (payload, "2026-11-21T18:00:00Z"))
    result, captured, url = fetch_play_by_play_observation(2026020001)
    assert result == payload
    assert captured == "2026-11-21T18:00:00Z"
    assert url.endswith("/gamecenter/2026020001/play-by-play")


def test_play_by_play_observation_allows_roster_spots_not_yet_available(monkeypatch):
    payload = {"id": 2026020001, "plays": []}
    monkeypatch.setattr(nhl_api, "fetch_json", lambda url: (payload, "2026-11-21T18:00:00Z"))
    result, _, _ = fetch_play_by_play_observation(2026020001)
    assert "rosterSpots" not in result


@pytest.mark.parametrize("spots", [
    {},
    [{"playerId": 0}],
    [{"playerId": True}],
    [{"playerId": 8470001}, {"playerId": 8470001}],
])
def test_play_by_play_observation_rejects_malformed_roster_spots(monkeypatch, spots):
    payload = {"id": 2026020001, "rosterSpots": spots}
    monkeypatch.setattr(nhl_api, "fetch_json", lambda url: (payload, "2026-11-21T18:00:00Z"))
    with pytest.raises(NHLResponseError):
        fetch_play_by_play_observation(2026020001)


def test_roster_spot_capture_records_available_ids(tmp_path, monkeypatch):
    schedule = tmp_path / "schedule.csv"
    with schedule.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "event_start_utc", "game_date", "game_id", "game_state", "schedule_state",
        ])
        writer.writeheader()
        writer.writerow({
            "event_start_utc": "2026-11-21T20:00:00Z", "game_date": "2026-11-21",
            "game_id": "2026020001", "game_state": "FUT", "schedule_state": "OK",
        })
    class DummyConnection:
        def close(self):
            pass
    monkeypatch.setattr(roster_spot_capture, "connect", lambda path: DummyConnection())
    monkeypatch.setattr(roster_spot_capture, "save_snapshot", lambda *args, **kwargs: 7)
    monkeypatch.setattr(
        roster_spot_capture, "fetch_play_by_play_observation",
        lambda game_id: (
            {"id": game_id, "rosterSpots": [{"playerId": 8470001}, {"playerId": 8470002}]},
            "2026-11-21T19:00:00Z",
            f"https://api-web.nhle.com/v1/gamecenter/{game_id}/play-by-play",
        ),
    )
    report = roster_spot_capture.capture_roster_spot_observations(
        schedule, tmp_path / "db.sqlite3", tmp_path / "out.csv", tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 19, 0, tzinfo=timezone.utc),
    )
    with (tmp_path / "out.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["roster_spots_status"] == "AVAILABLE"
    assert row["roster_spot_count"] == "2"
    assert json.loads(row["player_ids_json"]) == [8470001, 8470002]
    assert report["games_with_roster_spots_available"] == 1
    assert report["betting_status"] == "NO_BET"
