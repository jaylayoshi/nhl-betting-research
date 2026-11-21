import csv
import json
from datetime import datetime, timezone

import pytest

from nhl_research.player_slate_eligibility import audit_player_slate_eligibility, EVIDENCE_FIELDS, SCHEDULE_FIELDS


def _write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _schedule(**changes):
    row = {
        "observed_at_utc": "2026-11-21T16:00:00Z",
        "event_start_utc": "2026-11-21T23:00:00Z",
        "game_date": "2026-11-21", "game_id": "2026020301",
        "game_state": "FUT", "schedule_state": "OK",
        "home_team_abbrev": "VAN", "away_team_abbrev": "EDM",
    }
    row.update(changes)
    return row


def _evidence(**changes):
    row = {
        "game_id": "2026020301", "game_date": "2026-11-21",
        "event_start_utc": "2026-11-21T23:00:00Z",
        "team_abbrev": "VAN", "opponent_abbrev": "EDM",
        "player_id": "8478402", "player_name": "Example Player",
        "position_group": "skaters", "participation_status": "CONFIRMED",
        "source_evidence_type": "OFFICIAL_GAME_ROSTER",
        "source_observed_at_utc": "2026-11-21T17:00:00Z",
        "freshness_status": "FRESH", "review_priority": "CURRENT",
        "source_url": "https://www.nhl.com/example", "source_record_id": "record-1",
    }
    row.update(changes)
    return row


def _run(tmp_path, rows, schedules=None):
    schedule = tmp_path / "schedule.csv"
    evidence = tmp_path / "freshness.csv"
    _write(schedule, SCHEDULE_FIELDS, schedules if schedules is not None else [_schedule()])
    _write(evidence, EVIDENCE_FIELDS, rows)
    result = audit_player_slate_eligibility(schedule, evidence, tmp_path / "out.csv", tmp_path / "report.json")
    with (tmp_path / "out.csv").open(newline="", encoding="utf-8") as handle:
        output = list(csv.DictReader(handle))
    return result, output, json.loads((tmp_path / "report.json").read_text())


def test_only_fresh_confirmed_skater_with_roster_evidence_passes(tmp_path):
    result, rows, report = _run(tmp_path, [_evidence()])
    assert result["eligible_confirmed_skater_rows"] == 1
    assert rows[0]["sog_eligibility"] == "ELIGIBLE"
    assert report["permanent_ledger_modified"] is False
    assert report["betting_status"] == "NO_BET"


@pytest.mark.parametrize("changes,reason", [
    ({"participation_status": "EXPECTED"}, "PARTICIPATION_NOT_CONFIRMED"),
    ({"participation_status": "QUESTIONABLE"}, "PARTICIPATION_NOT_CONFIRMED"),
    ({"position_group": "goalies"}, "NOT_A_SKATER"),
    ({"source_evidence_type": "OFFICIAL_GAME_PREVIEW"}, "EVIDENCE_TYPE_NOT_GAME_ROSTER_OR_LINEUP"),
    ({"source_evidence_type": "OFFICIAL_STARTING_GOALIE_ANNOUNCEMENT"}, "EVIDENCE_TYPE_NOT_GAME_ROSTER_OR_LINEUP"),
    ({"freshness_status": "STALE"}, "EVIDENCE_NOT_FRESH"),
    ({"freshness_status": "EVENT_STARTED"}, "EVIDENCE_NOT_FRESH"),
    ({"review_priority": "REVIEW_NOW"}, "EVIDENCE_NOT_CURRENT"),
    ({"team_abbrev": "BOS", "opponent_abbrev": "EDM"}, "TEAM_PAIR_MISMATCH"),
    ({"event_start_utc": "2026-11-22T23:00:00Z"}, "GAME_DATE_OR_EVENT_START_MISMATCH"),
    ({"source_observed_at_utc": "2026-11-21T23:00:00Z"}, "SOURCE_OBSERVATION_NOT_PRE_EVENT"),
    ({"source_url": "http://www.nhl.com/example"}, "SOURCE_URL_NOT_HTTPS"),
])
def test_unsafe_or_ineligible_evidence_is_excluded_with_reason(tmp_path, changes, reason):
    _, rows, report = _run(tmp_path, [_evidence(**changes)])
    assert rows[0]["sog_eligibility"] == "EXCLUDED"
    assert rows[0]["eligibility_reason"] == reason
    assert report["excluded_rows"] == 1


def test_schedule_not_future_or_capture_after_event_is_excluded(tmp_path):
    _, rows, _ = _run(tmp_path, [_evidence()], [_schedule(game_state="LIVE")])
    assert rows[0]["eligibility_reason"] == "SCHEDULE_NOT_FUTURE_OR_OK"
    _, rows, _ = _run(tmp_path, [_evidence()], [_schedule(observed_at_utc="2026-11-22T00:00:00Z")])
    assert rows[0]["eligibility_reason"] == "SCHEDULE_CAPTURE_NOT_PRE_EVENT"


def test_missing_schedule_game_is_excluded(tmp_path):
    _, rows, _ = _run(tmp_path, [_evidence()], [])
    assert rows[0]["eligibility_reason"] == "MISSING_GAME_IN_CURRENT_SCHEDULE"


def test_empty_evidence_is_safe_no_bet(tmp_path):
    result, rows, report = _run(tmp_path, [])
    assert rows == []
    assert result["status"] == "NO_ELIGIBLE_CONFIRMED_SKATERS"
    assert report["betting_status"] == "NO_BET"


def test_duplicate_game_player_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="duplicate game/player"):
        _run(tmp_path, [_evidence(), _evidence(source_record_id="record-2")])
