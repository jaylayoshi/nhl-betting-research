import csv
import json
from datetime import datetime, timezone

import pytest

from nhl_research.lineup_monitoring import audit_lineup_history


def _schedule(path):
    fields = ["observed_at_utc", "event_start_utc", "game_date", "game_id",
              "game_state", "schedule_state", "home_team_abbrev", "away_team_abbrev"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow({
            "observed_at_utc": "2026-11-21T12:00:00Z",
            "event_start_utc": "2026-11-21T23:00:00Z",
            "game_date": "2026-11-21", "game_id": "2026020301",
            "game_state": "FUT", "schedule_state": "OK",
            "home_team_abbrev": "VAN", "away_team_abbrev": "EDM",
        })


def _payload(home_forwards, away_forwards=None, with_stats=True):
    payload = {
        "id": 2026020301, "gameDate": "2026-11-21",
        "homeTeam": {"abbrev": "VAN"}, "awayTeam": {"abbrev": "EDM"},
    }
    if with_stats:
        payload["playerByGameStats"] = {
            "homeTeam": {
                "forwards": [{"playerId": p} for p in home_forwards],
                "defense": [{"playerId": 10}], "goalies": [{"playerId": 20}],
            },
            "awayTeam": {
                "forwards": [{"playerId": p} for p in (away_forwards or [3])],
                "defense": [], "goalies": [{"playerId": 30}],
            },
        }
    return payload


def _archive_snapshot(root, snapshot_id, captured, payload):
    day = datetime.fromisoformat(captured.replace("Z", "+00:00")).strftime("%Y/%m/%d")
    path = root / day / f"snapshot-{snapshot_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "snapshot_id": snapshot_id, "source": "nhl_api",
        "source_url": "https://api-web.nhle.com/v1/gamecenter/2026020301/boxscore",
        "retrieved_at": captured, "event_id": "2026020301",
        "payload_sha256": "a" * 64, "validation_status": "VALID",
        "payload": payload,
    }), encoding="utf-8")


def _run(tmp_path):
    schedule = tmp_path / "schedule.csv"
    _schedule(schedule)
    return audit_lineup_history(
        tmp_path / "archive", schedule,
        tmp_path / "history.csv", tmp_path / "summary.csv",
        tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 18, tzinfo=timezone.utc),
    )


def test_tracks_first_player_stats_availability_and_repeated_snapshots(tmp_path):
    archive = tmp_path / "archive"
    _archive_snapshot(archive, 1, "2026-11-21T12:30:00Z", _payload([], with_stats=False))
    _archive_snapshot(archive, 2, "2026-11-21T13:00:00Z", _payload([1, 2]))
    report = _run(tmp_path)
    assert report["gamecenter_snapshot_count"] == 2
    assert report["games_with_player_stats_available"] == 1
    with (tmp_path / "summary.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["first_player_stats_available_at_utc"] == "2026-11-21T13:00:00Z"
    assert row["latest_player_stats_status"] == "AVAILABLE"
    assert row["player_stats_unavailable_snapshot_count"] == "1"


def test_detects_added_and_removed_source_listed_player_ids(tmp_path):
    archive = tmp_path / "archive"
    _archive_snapshot(archive, 1, "2026-11-21T12:30:00Z", _payload([1, 2]))
    _archive_snapshot(archive, 2, "2026-11-21T13:00:00Z", _payload([2, 3]))
    report = _run(tmp_path)
    with (tmp_path / "history.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    van_rows = [row for row in rows if row["team_abbrev"] == "VAN"]
    assert van_rows[0]["added_player_ids_json"] == "[]"
    assert van_rows[0]["removed_player_ids_json"] == "[]"
    assert van_rows[1]["added_player_ids_json"] == "[3]"
    assert van_rows[1]["removed_player_ids_json"] == "[1]"
    assert van_rows[1]["lineup_change_detected"] == "True"
    assert report["team_player_list_change_count"] == 1


def test_never_confirms_participation_or_starting_goalie(tmp_path):
    archive = tmp_path / "archive"
    _archive_snapshot(archive, 1, "2026-11-21T12:30:00Z", _payload([1]))
    _run(tmp_path)
    with (tmp_path / "history.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert {row["participation_confirmation"] for row in rows} == {"NOT_ESTABLISHED"}


def test_ignores_non_gamecenter_and_non_upcoming_game_snapshots(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "other.json").write_text(json.dumps({
        "source_url": "https://api-web.nhle.com/v1/score/now"
    }), encoding="utf-8")
    report = _run(tmp_path)
    assert report["gamecenter_snapshot_count"] == 0
    assert report["status"] == "NO_GAMECENTER_HISTORY"


def test_rejects_invalid_player_ids_in_archived_gamecenter_snapshot(tmp_path):
    archive = tmp_path / "archive"
    payload = _payload([0])
    _archive_snapshot(archive, 1, "2026-11-21T12:30:00Z", payload)
    with pytest.raises(ValueError, match="invalid playerId"):
        _run(tmp_path)


def test_summary_includes_upcoming_games_without_any_capture(tmp_path):
    report = _run(tmp_path)
    with (tmp_path / "summary.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["gamecenter_snapshot_count"] == "0"
    assert row["latest_player_stats_status"] == "NO_CAPTURE"
    assert report["games_with_gamecenter_history"] == 0


def test_ignores_archive_dates_outside_recent_lookback(tmp_path):
    archive = tmp_path / "archive"
    _archive_snapshot(archive, 1, "2026-11-17T12:30:00Z", _payload([1]))
    report = _run(tmp_path)
    assert report["gamecenter_snapshot_count"] == 0
    assert report["archive_scan_cutoff_date"] == "2026-11-18"
