import csv
import json
from datetime import datetime, timezone

import pytest

from nhl_research.roster_spot_monitoring import audit_roster_spot_history


def _schedule(path):
    fields = ["game_id", "game_date", "event_start_utc", "game_state", "schedule_state",
              "home_team_id", "away_team_id", "home_team_abbrev", "away_team_abbrev"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow({
            "game_id": "2026020301", "game_date": "2026-11-21",
            "event_start_utc": "2026-11-21T23:00:00Z", "game_state": "FUT", "schedule_state": "OK",
            "home_team_id": "23", "away_team_id": "22",
            "home_team_abbrev": "VAN", "away_team_abbrev": "EDM",
        })


def _snapshot(root, sid, captured, spots_marker="missing", spots=None):
    payload = {
        "id": 2026020301, "gameDate": "2026-11-21",
        "homeTeam": {"id": 23, "abbrev": "VAN"},
        "awayTeam": {"id": 22, "abbrev": "EDM"},
    }
    if spots_marker != "missing":
        payload["rosterSpots"] = spots
    day = captured[:10].replace("-", "/")
    path = root / day / f"snapshot-{sid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "snapshot_id": sid, "source": "nhl_api",
        "source_url": "https://api-web.nhle.com/v1/gamecenter/2026020301/play-by-play",
        "retrieved_at": captured, "event_id": "2026020301",
        "payload_sha256": "a" * 64, "validation_status": "VALID", "payload": payload,
    }), encoding="utf-8")


def _run(tmp_path):
    schedule = tmp_path / "schedule.csv"
    _schedule(schedule)
    return audit_roster_spot_history(
        tmp_path / "archive", schedule, tmp_path / "history.csv",
        tmp_path / "summary.csv", tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 18, tzinfo=timezone.utc),
    )


def test_distinguishes_missing_field_empty_array_and_nonempty_roster(tmp_path):
    archive = tmp_path / "archive"
    _snapshot(archive, 1, "2026-11-21T12:00:00Z")
    _snapshot(archive, 2, "2026-11-21T13:00:00Z", "present", [])
    _snapshot(archive, 3, "2026-11-21T14:00:00Z", "present", [
        {"playerId": 101, "teamId": 23, "positionCode": "G"},
        {"playerId": 102, "teamId": 22, "positionCode": "C"},
    ])
    report = _run(tmp_path)
    assert report["games_with_roster_spots_available"] == 1
    assert report["games_with_nonempty_roster_spots"] == 1
    with (tmp_path / "summary.csv").open(newline="", encoding="utf-8") as handle:
        summary = next(csv.DictReader(handle))
    assert summary["roster_spots_missing_snapshot_count"] == "1"
    assert summary["roster_spots_available_snapshot_count"] == "2"
    assert summary["first_roster_spots_available_at_utc"] == "2026-11-21T13:00:00Z"
    assert summary["first_nonempty_roster_spots_at_utc"] == "2026-11-21T14:00:00Z"
    assert summary["latest_roster_spots_status"] == "AVAILABLE_NONEMPTY"


def test_tracks_team_specific_additions_and_removals(tmp_path):
    archive = tmp_path / "archive"
    _snapshot(archive, 1, "2026-11-21T12:00:00Z", "present", [
        {"playerId": 101, "teamId": 23, "positionCode": "C", "firstName": {"default": "Alpha"}, "lastName": {"default": "Skater"}, "sweaterNumber": 12},
        {"playerId": 201, "teamId": 22, "positionCode": "G"},
    ])
    _snapshot(archive, 2, "2026-11-21T13:00:00Z", "present", [
        {"playerId": 102, "teamId": 23, "positionCode": "C", "firstName": {"default": "Beta"}, "lastName": {"default": "Skater"}, "sweaterNumber": 13},
        {"playerId": 201, "teamId": 22, "positionCode": "G"},
    ])
    report = _run(tmp_path)
    with (tmp_path / "history.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    van = [r for r in rows if r["team_abbrev"] == "VAN"]
    assert van[1]["added_player_ids_json"] == "[102]"
    assert van[1]["removed_player_ids_json"] == "[101]"
    assert van[1]["source_list_change_detected"] == "True"
    details = json.loads(van[1]["listed_player_details_json"])
    assert details[0]["player_id"] == 102
    assert details[0]["player_name"] == "Beta Skater"
    assert details[0]["position_code"] == "C"
    assert details[0]["sweater_number"] == 13
    assert report["team_source_list_change_count"] == 1


def test_rejects_roster_spot_for_unrelated_team(tmp_path):
    archive = tmp_path / "archive"
    _snapshot(archive, 1, "2026-11-21T12:00:00Z", "present", [
        {"playerId": 101, "teamId": 99, "positionCode": "C"},
    ])
    with pytest.raises(ValueError, match="not in scheduled game"):
        _run(tmp_path)


def test_never_confirms_participation_or_starting_goalie(tmp_path):
    archive = tmp_path / "archive"
    _snapshot(archive, 1, "2026-11-21T12:00:00Z", "present", [
        {"playerId": 101, "teamId": 23, "positionCode": "G"},
    ])
    _run(tmp_path)
    with (tmp_path / "history.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert {r["participation_confirmation"] for r in rows} == {"NOT_ESTABLISHED"}


def test_no_capture_produces_summary_without_history_rows(tmp_path):
    report = _run(tmp_path)
    assert report["play_by_play_snapshot_count"] == 0
    assert report["status"] == "NO_PLAY_BY_PLAY_HISTORY"
    with (tmp_path / "summary.csv").open(newline="", encoding="utf-8") as handle:
        summary = next(csv.DictReader(handle))
    assert summary["latest_roster_spots_status"] == "NO_CAPTURE"
