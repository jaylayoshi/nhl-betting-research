import csv
from datetime import datetime, timezone

import pytest

from nhl_research.roster_source_coverage import audit_roster_source_coverage


def _write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


SCHEDULE_FIELDS = ["game_id", "game_date", "event_start_utc", "game_state", "schedule_state",
                   "home_team_abbrev", "away_team_abbrev"]
HISTORY_FIELDS = ["captured_at_utc", "game_id", "team_abbrev", "opponent_abbrev",
                  "roster_spots_status", "listed_player_count", "listed_goalie_count",
                  "source_list_change_detected", "snapshot_id"]


def _fixtures(tmp_path, history):
    schedule = tmp_path / "schedule.csv"
    _write(schedule, SCHEDULE_FIELDS, [{
        "game_id": "2026020301", "game_date": "2026-11-21",
        "event_start_utc": "2026-11-21T23:00:00Z", "game_state": "FUT", "schedule_state": "OK",
        "home_team_abbrev": "VAN", "away_team_abbrev": "EDM",
    }])
    hist = tmp_path / "history.csv"
    _write(hist, HISTORY_FIELDS, history)
    return schedule, hist


def _row(team, opponent, status, count, captured, sid, goalies="0", changed="False"):
    return {"captured_at_utc": captured, "game_id": "2026020301",
            "team_abbrev": team, "opponent_abbrev": opponent,
            "roster_spots_status": status, "listed_player_count": count,
            "listed_goalie_count": goalies, "source_list_change_detected": changed,
            "snapshot_id": sid}


def _run(tmp_path, history, now=datetime(2026, 11, 21, 18, tzinfo=timezone.utc), stale=60):
    schedule, hist = _fixtures(tmp_path, history)
    return audit_roster_source_coverage(schedule, hist, tmp_path / "coverage.csv",
                                        tmp_path / "report.json", now_utc=now,
                                        stale_after_minutes=stale)


def test_distinguishes_no_capture_missing_empty_and_populated(tmp_path):
    history = [
        _row("VAN", "EDM", "NOT_YET_AVAILABLE", "", "2026-11-21T17:00:00Z", "1"),
        _row("VAN", "EDM", "AVAILABLE", "0", "2026-11-21T17:10:00Z", "2"),
        _row("VAN", "EDM", "AVAILABLE", "22", "2026-11-21T17:30:00Z", "3", "2"),
        _row("EDM", "VAN", "AVAILABLE", "0", "2026-11-21T17:30:00Z", "3"),
    ]
    report = _run(tmp_path, history)
    assert report["source_coverage_status_counts"] == {
        "POPULATED": 1, "EMPTY_ONLY": 1, "FIELD_NOT_AVAILABLE": 0, "CAPTURE_FAILED": 0,
        "NO_CAPTURE": 0, "OUTSIDE_MONITOR_WINDOW": 0
    }
    assert report["freshness_status_counts"]["FRESH"] == 2
    with (tmp_path / "coverage.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    van = next(r for r in rows if r["team_abbrev"] == "VAN")
    assert van["first_populated_roster_at_utc"] == "2026-11-21T17:30:00Z"
    assert van["latest_listed_player_count"] == "22"
    assert van["source_coverage_status"] == "POPULATED"


def test_marks_stale_capture_and_no_capture(tmp_path):
    history = [_row("VAN", "EDM", "AVAILABLE", "0", "2026-11-21T16:00:00Z", "1")]
    report = _run(tmp_path, history)
    assert report["freshness_status_counts"]["STALE"] == 1
    assert report["freshness_status_counts"]["NO_CAPTURE"] == 1
    assert report["source_coverage_status_counts"]["NO_CAPTURE"] == 1


def test_rejects_history_team_mismatch(tmp_path):
    history = [_row("CGY", "EDM", "AVAILABLE", "0", "2026-11-21T17:30:00Z", "1")]
    with pytest.raises(ValueError, match="team identity"):
        _run(tmp_path, history)


def test_rejects_future_capture(tmp_path):
    history = [_row("VAN", "EDM", "AVAILABLE", "0", "2026-11-21T18:01:00Z", "1")]
    with pytest.raises(ValueError, match="future"):
        _run(tmp_path, history)


def test_empty_history_creates_all_team_game_rows(tmp_path):
    report = _run(tmp_path, [])
    assert report["scheduled_team_game_rows"] == 2
    assert report["source_coverage_status_counts"]["NO_CAPTURE"] == 2
    assert report["freshness_status_counts"]["NO_CAPTURE"] == 2


def test_rejects_duplicate_snapshot_team_observation(tmp_path):
    row = _row("VAN", "EDM", "AVAILABLE", "0", "2026-11-21T17:30:00Z", "1")
    with pytest.raises(ValueError, match="duplicate"):
        _run(tmp_path, [row, row])



def test_latest_explicit_empty_roster_preserves_zero_counts(tmp_path):
    history = [
        _row("VAN", "EDM", "AVAILABLE", "0", "2026-11-21T17:30:00Z", "1", "0"),
        _row("EDM", "VAN", "NOT_YET_AVAILABLE", "", "2026-11-21T17:30:00Z", "1"),
    ]
    _run(tmp_path, history)
    with (tmp_path / "coverage.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    van = next(r for r in rows if r["team_abbrev"] == "VAN")
    edm = next(r for r in rows if r["team_abbrev"] == "EDM")
    assert van["latest_roster_spots_status"] == "AVAILABLE_EMPTY"
    assert van["latest_listed_player_count"] == "0"
    assert van["latest_listed_goalie_count"] == "0"
    assert edm["latest_listed_player_count"] == ""




def test_latest_capture_failure_is_exposed_in_coverage(tmp_path):
    schedule, history = _fixtures(tmp_path, [])
    capture = tmp_path / "capture.csv"
    _write(capture, ["game_id", "capture_status", "error_type", "error_message"], [{
        "game_id": "2026020301", "capture_status": "CAPTURE_FAILED",
        "error_type": "TimeoutError", "error_message": "NHL endpoint timed out",
    }])
    report = audit_roster_source_coverage(
        schedule, history, tmp_path / "coverage.csv", tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 18, tzinfo=timezone.utc), capture_csv=capture,
    )
    assert report["capture_failure_count"] == 1
    assert report["source_coverage_status_counts"]["CAPTURE_FAILED"] == 2
    with (tmp_path / "coverage.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert all(r["latest_capture_attempt_status"] == "CAPTURE_FAILED" for r in rows)
    assert all(r["latest_capture_error_type"] == "TimeoutError" for r in rows)
    assert report["betting_status"] == "NO_BET"


def test_successful_capture_is_not_a_capture_failure(tmp_path):
    schedule, history = _fixtures(tmp_path, [])
    capture = tmp_path / "capture.csv"
    _write(capture, ["game_id", "capture_status", "error_type", "error_message"], [{
        "game_id": "2026020301", "capture_status": "CAPTURED", "error_type": "", "error_message": "",
    }])
    report = audit_roster_source_coverage(
        schedule, history, tmp_path / "coverage.csv", tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 18, tzinfo=timezone.utc), capture_csv=capture,
    )
    assert report["capture_failure_count"] == 0
    assert report["source_coverage_status_counts"]["CAPTURE_FAILED"] == 0


def test_unselected_game_beyond_capture_window_is_not_a_capture_failure(tmp_path):
    schedule, history = _fixtures(tmp_path, [])
    with schedule.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=SCHEDULE_FIELDS)
        writer.writeheader()
        writer.writerow({
            "game_id": "2026020301", "game_date": "2026-11-22",
            "event_start_utc": "2026-11-22T23:00:00Z", "game_state": "FUT", "schedule_state": "OK",
            "home_team_abbrev": "VAN", "away_team_abbrev": "EDM",
        })
    report = audit_roster_source_coverage(
        schedule, history, tmp_path / "coverage.csv", tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 18, tzinfo=timezone.utc),
        monitor_window_hours=12,
    )
    assert report["source_coverage_status_counts"]["OUTSIDE_MONITOR_WINDOW"] == 2
    assert report["source_coverage_status_counts"]["NO_CAPTURE"] == 0
    assert report["freshness_status_counts"]["NOT_IN_WINDOW"] == 2
