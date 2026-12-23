import csv
from datetime import datetime, timezone

import pytest

from nhl_research.game_day_review_queue import build_game_day_review_queue


SCHEDULE_FIELDS = [
    "game_id", "game_date", "event_start_utc", "game_state", "schedule_state",
    "home_team_abbrev", "away_team_abbrev",
]
EVIDENCE_FIELDS = [
    "game_id", "game_date", "event_start_utc", "team_abbrev", "opponent_abbrev",
    "player_id", "player_name", "position_group", "participation_status",
    "freshness_status", "review_priority", "source_observed_at_utc", "source_url",
]
COVERAGE_FIELDS = [
    "game_id", "game_date", "event_start_utc", "team_abbrev", "opponent_abbrev",
    "minutes_until_event", "source_coverage_status", "freshness_status",
    "latest_roster_spots_status", "latest_listed_player_count",
    "latest_listed_goalie_count", "latest_capture_at_utc",
    "team_source_list_change_count", "capture_attempt_count", "capture_failure_count",
    "latest_capture_attempt_status", "latest_capture_error_type", "latest_capture_error_message",
]


def _write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _schedule(event="2026-11-22T00:00:00Z"):
    return [{
        "game_id": "2026020301", "game_date": "2026-11-21",
        "event_start_utc": event, "game_state": "FUT", "schedule_state": "OK",
        "home_team_abbrev": "VAN", "away_team_abbrev": "EDM",
    }]


def _coverage(team, opponent, status="POPULATED", freshness="FRESH", listed="20"):
    return {
        "game_id": "2026020301", "game_date": "2026-11-21",
        "event_start_utc": "2026-11-22T00:00:00Z",
        "team_abbrev": team, "opponent_abbrev": opponent,
        "minutes_until_event": "360", "source_coverage_status": status,
        "freshness_status": freshness, "latest_roster_spots_status": "AVAILABLE_NONEMPTY",
        "latest_listed_player_count": listed, "latest_listed_goalie_count": "2",
        "latest_capture_at_utc": "2026-11-21T17:00:00Z",
        "team_source_list_change_count": "0", "capture_attempt_count": "1",
        "capture_failure_count": "0", "latest_capture_attempt_status": "CAPTURED",
        "latest_capture_error_type": "", "latest_capture_error_message": "",
    }


def _evidence(player_id="8478402", status="CONFIRMED", freshness="STALE",
              priority="REVIEW_NOW", team="VAN", opponent="EDM"):
    return {
        "game_id": "2026020301", "game_date": "2026-11-21",
        "event_start_utc": "2026-11-22T00:00:00Z",
        "team_abbrev": team, "opponent_abbrev": opponent,
        "player_id": player_id, "player_name": "Example Player",
        "position_group": "skaters", "participation_status": status,
        "freshness_status": freshness, "review_priority": priority,
        "source_observed_at_utc": "2026-11-21T17:00:00Z",
        "source_url": "https://www.nhl.com/example",
    }


def _run(tmp_path, evidence, coverage, now=datetime(2026, 11, 21, 18, tzinfo=timezone.utc)):
    schedule_path = tmp_path / "schedule.csv"
    evidence_path = tmp_path / "evidence.csv"
    coverage_path = tmp_path / "coverage.csv"
    _write(schedule_path, SCHEDULE_FIELDS, _schedule())
    _write(evidence_path, EVIDENCE_FIELDS, evidence)
    _write(coverage_path, COVERAGE_FIELDS, coverage)
    report = build_game_day_review_queue(
        schedule_path, evidence_path, coverage_path,
        tmp_path / "queue.csv", tmp_path / "report.json", now_utc=now,
    )
    with (tmp_path / "queue.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return report, rows


def test_builds_team_and_player_rows_and_preserves_status(tmp_path):
    report, rows = _run(
        tmp_path, [_evidence()], [_coverage("VAN", "EDM"), _coverage("EDM", "VAN")],
    )
    assert report["team_review_rows"] == 2
    assert report["player_review_rows"] == 1
    player = next(row for row in rows if row["row_type"] == "PLAYER")
    assert player["participation_status"] == "CONFIRMED"
    assert player["queue_priority"] == "REVIEW_NOW"
    assert player["review_action"] == "RECHECK_PLAYER_SOURCE_NOW"


def test_no_evidence_near_event_requests_human_review_not_out(tmp_path):
    report, rows = _run(
        tmp_path, [], [_coverage("VAN", "EDM"), _coverage("EDM", "VAN")],
        now=datetime(2026, 11, 21, 19, tzinfo=timezone.utc),
    )
    team = next(row for row in rows if row["row_type"] == "TEAM" and row["team_abbrev"] == "VAN")
    assert team["queue_priority"] == "REVIEW_NOW"
    assert team["review_action"] == "CHECK_OFFICIAL_TEAM_LINEUP_SOURCE"
    assert team["participation_status"] == ""
    assert team["out_player_evidence_count"] == "0"
    assert report["teams_without_approved_player_evidence"] == 2


def test_explicit_empty_roster_does_not_mean_empty_lineup_or_out(tmp_path):
    report, rows = _run(
        tmp_path, [], [
            _coverage("VAN", "EDM", status="EMPTY_ONLY", listed="0"),
            _coverage("EDM", "VAN", status="EMPTY_ONLY", listed="0"),
        ], now=datetime(2026, 11, 21, 19, tzinfo=timezone.utc),
    )
    team = next(row for row in rows if row["row_type"] == "TEAM")
    assert team["queue_priority"] == "REVIEW_NOW"
    assert team["roster_source_coverage_status"] == "EMPTY_ONLY"
    assert team["out_player_evidence_count"] == "0"


def test_stale_player_evidence_is_queued_before_game(tmp_path):
    _, rows = _run(
        tmp_path, [_evidence(priority="REVIEW_BEFORE_GAME")],
        [_coverage("VAN", "EDM"), _coverage("EDM", "VAN")],
        now=datetime(2026, 11, 21, 18, tzinfo=timezone.utc),
    )
    player = next(row for row in rows if row["row_type"] == "PLAYER")
    assert player["queue_priority"] == "REVIEW_BEFORE_GAME"
    assert player["participation_status"] == "CONFIRMED"


def test_outside_monitor_window_is_not_misclassified_as_capture_failure(tmp_path):
    _, rows = _run(
        tmp_path, [],
        [
            _coverage("VAN", "EDM", status="OUTSIDE_MONITOR_WINDOW", freshness="NOT_IN_WINDOW", listed=""),
            _coverage("EDM", "VAN", status="OUTSIDE_MONITOR_WINDOW", freshness="NOT_IN_WINDOW", listed=""),
        ],
        now=datetime(2026, 11, 21, 12, tzinfo=timezone.utc),
    )
    team = next(row for row in rows if row["row_type"] == "TEAM")
    assert team["queue_priority"] == "MONITOR"
    assert team["roster_source_coverage_status"] == "OUTSIDE_MONITOR_WINDOW"



def test_capture_failure_is_given_retry_action_and_reason(tmp_path):
    failed = _coverage("VAN", "EDM")
    failed.update({
        "capture_attempt_count": "1", "capture_failure_count": "1",
        "latest_capture_attempt_status": "CAPTURE_FAILED",
        "latest_capture_error_type": "TimeoutError",
        "latest_capture_error_message": "NHL endpoint timed out",
    })
    other = _coverage("EDM", "VAN")
    other.update({
        "capture_attempt_count": "1", "capture_failure_count": "0",
        "latest_capture_attempt_status": "CAPTURED",
        "latest_capture_error_type": "", "latest_capture_error_message": "",
    })
    _, rows = _run(tmp_path, [], [failed, other])
    team = next(r for r in rows if r["row_type"] == "TEAM" and r["team_abbrev"] == "VAN")
    assert team["review_action"] == "RETRY_FAILED_ROSTER_CAPTURE"
    assert team["queue_priority"] == "CHECK_SOURCE_COVERAGE"
    assert "TimeoutError" in team["review_reason"]
    assert "NHL endpoint timed out" in team["review_reason"]


def test_duplicate_game_player_evidence_is_rejected(tmp_path):
    rows = [_evidence(), _evidence()]
    with pytest.raises(ValueError, match="duplicate game/player"):
        _run(tmp_path, rows, [_coverage("VAN", "EDM"), _coverage("EDM", "VAN")])


def test_missing_team_coverage_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="Missing roster coverage"):
        _run(tmp_path, [], [_coverage("VAN", "EDM")])


def test_empty_future_schedule_produces_header_only_queue(tmp_path):
    schedule_path = tmp_path / "schedule.csv"
    evidence_path = tmp_path / "evidence.csv"
    coverage_path = tmp_path / "coverage.csv"
    _write(schedule_path, SCHEDULE_FIELDS, [])
    _write(evidence_path, EVIDENCE_FIELDS, [])
    _write(coverage_path, COVERAGE_FIELDS, [])
    report = build_game_day_review_queue(
        schedule_path, evidence_path, coverage_path,
        tmp_path / "queue.csv", tmp_path / "report.json",
        now_utc=datetime(2026, 11, 21, 18, tzinfo=timezone.utc),
    )
    assert report["queue_rows"] == 0
    assert report["status"] == "NO_FUTURE_GAMES_TO_REVIEW"


def test_non_utc_clock_is_rejected(tmp_path):
    schedule_path = tmp_path / "schedule.csv"
    evidence_path = tmp_path / "evidence.csv"
    coverage_path = tmp_path / "coverage.csv"
    _write(schedule_path, SCHEDULE_FIELDS, _schedule())
    _write(evidence_path, EVIDENCE_FIELDS, [])
    _write(coverage_path, COVERAGE_FIELDS, [_coverage("VAN", "EDM"), _coverage("EDM", "VAN")])
    with pytest.raises(ValueError, match="UTC"):
        build_game_day_review_queue(
            schedule_path, evidence_path, coverage_path,
            tmp_path / "queue.csv", tmp_path / "report.json",
            now_utc=datetime(2026, 11, 21, 18),
        )


def test_historical_evidence_absent_from_current_schedule_is_excluded_not_fatal(tmp_path):
    historical = _evidence()
    historical["game_id"] = "2026020359"
    historical["game_date"] = "2026-11-21"
    historical["event_start_utc"] = "2026-11-21T18:00:00Z"
    report, rows = _run(
        tmp_path, [historical],
        [_coverage("VAN", "EDM"), _coverage("EDM", "VAN")],
    )
    assert report["evidence_rows_outside_captured_schedule"] == 1
    assert report["player_review_rows"] == 0
    assert len([row for row in rows if row["row_type"] == "TEAM"]) == 2
    assert not [row for row in rows if row["row_type"] == "PLAYER"]
