import csv
from datetime import datetime, timezone

import pytest

from nhl_research.player_evidence_update_worksheet import (
    SOURCE_FIELDS, WORKSHEET_FIELDS, build_player_evidence_update_worksheet,
)


def _write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _schedule():
    return {
        "game_id": "2026020301", "game_date": "2026-11-22",
        "event_start_utc": "2026-11-22T23:00:00Z", "game_state": "FUT",
        "schedule_state": "OK", "home_team_abbrev": "VAN",
        "away_team_abbrev": "EDM",
    }


def _queue(team="VAN", priority="REVIEW_NOW", row_type="TEAM"):
    return {
        "queue_rank": "1", "queue_priority": priority,
        "review_action": "CHECK_OFFICIAL_TEAM_LINEUP_SOURCE",
        "row_type": row_type, "game_id": "2026020301",
        "game_date": "2026-11-22", "event_start_utc": "2026-11-22T23:00:00Z",
        "team_abbrev": team, "opponent_abbrev": "EDM" if team == "VAN" else "VAN",
    }


def _run(tmp_path, schedule_rows=None, queue_rows=None, now=None):
    schedule_path = tmp_path / "schedule.csv"
    queue_path = tmp_path / "queue.csv"
    _write(schedule_path, list(_schedule()), schedule_rows if schedule_rows is not None else [_schedule()])
    _write(queue_path, list(_queue()), queue_rows if queue_rows is not None else [_queue()])
    return build_player_evidence_update_worksheet(
        schedule_path, queue_path, tmp_path / "worksheet.csv", tmp_path / "report.json",
        now_utc=now or datetime(2026, 11, 21, 20, tzinfo=timezone.utc),
    ), tmp_path / "worksheet.csv"


def test_worksheet_prefills_only_schedule_identity_and_leaves_claims_blank(tmp_path):
    report, path = _run(tmp_path)
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert report["worksheet_rows"] == 1
    assert report["player_identity_fields_prefilled"] == 0
    assert report["participation_claims_created"] == 0
    assert rows[0]["game_id"] == "2026020301"
    assert rows[0]["team_abbrev"] == "VAN"
    assert rows[0]["player_id"] == ""
    assert rows[0]["player_name"] == ""
    assert rows[0]["source_claim"] == ""
    assert rows[0]["source_url"] == ""
    assert rows[0]["worksheet_status"] == "FILL_ONLY_AFTER_REVIEWING_AN_OFFICIAL_SOURCE"
    assert tuple(rows[0].keys()) == WORKSHEET_FIELDS


def test_non_team_queue_rows_are_ignored(tmp_path):
    report, path = _run(tmp_path, queue_rows=[_queue(row_type="PLAYER")])
    assert report["worksheet_rows"] == 0
    with path.open(newline="", encoding="utf-8") as handle:
        assert list(csv.DictReader(handle)) == []


def test_monitor_only_priority_is_not_actionable(tmp_path):
    report, _ = _run(tmp_path, queue_rows=[_queue(priority="MONITOR")])
    assert report["worksheet_rows"] == 0


def test_duplicate_game_team_queue_rows_rejected(tmp_path):
    with pytest.raises(ValueError, match="duplicate game/team"):
        _run(tmp_path, queue_rows=[_queue(), _queue()])


def test_queue_team_must_match_schedule(tmp_path):
    with pytest.raises(ValueError, match="team identity"):
        _run(tmp_path, queue_rows=[_queue(team="BOS")])


def test_queue_event_identity_must_match_schedule(tmp_path):
    bad = _queue()
    bad["event_start_utc"] = "2026-11-22T22:00:00Z"
    with pytest.raises(ValueError, match="date/event identity"):
        _run(tmp_path, queue_rows=[bad])


def test_started_game_is_rejected_from_worksheet(tmp_path):
    with pytest.raises(ValueError, match="only future scheduled games"):
        _run(tmp_path, now=datetime(2026, 11, 23, 0, tzinfo=timezone.utc))


def test_invalid_schedule_timestamp_is_rejected(tmp_path):
    bad = _schedule()
    bad["event_start_utc"] = "2026-11-22T23:00:00"
    with pytest.raises(ValueError, match="UTC"):
        _run(tmp_path, schedule_rows=[bad])


def test_roster_listing_is_never_copied_into_worksheet(tmp_path):
    report, path = _run(tmp_path)
    assert report["roster_listing_ids_copied"] == 0
    with path.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert all(row[field] == "" for field in (
        "player_id", "player_name", "position_group", "source_claim",
        "source_evidence_type", "source_evidence_excerpt",
    ))
