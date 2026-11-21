import csv
import json
import pytest

from nhl_research.player_slate_reconciliation import (
    PLAYER_FIELDS, SCHEDULE_FIELDS, reconcile_player_slate,
)


def _write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _schedule(**overrides):
    row = {
        "observed_at_utc": "2026-11-20T14:00:00Z",
        "event_start_utc": "2026-11-20T23:00:00Z",
        "game_date": "2026-11-20",
        "game_id": "2026020301",
        "game_state": "FUT",
        "schedule_state": "OK",
        "home_team_abbrev": "VAN",
        "away_team_abbrev": "EDM",
        "source_url": "https://api-web.nhle.com/v1/schedule/now",
        "source_record_id": "2026020301",
    }
    row.update(overrides)
    return row


def _player(**overrides):
    row = {
        "observed_at_utc": "2026-11-20T15:00:00Z",
        "event_start_utc": "2026-11-20T23:00:00Z",
        "game_id": "2026020301",
        "game_date": "2026-11-20",
        "team_abbrev": "VAN",
        "opponent_abbrev": "EDM",
        "player_id": "8470001",
        "player_name": "Example Player",
        "position_group": "skaters",
        "participation_status": "CONFIRMED",
        "source_url": "https://example.com/lineup",
        "source_record_id": "lineup-1",
    }
    row.update(overrides)
    return row


def _run(tmp_path, schedules, players):
    schedule, slate = tmp_path / "schedule.csv", tmp_path / "players.csv"
    output, report = tmp_path / "reconciled.csv", tmp_path / "report.json"
    _write(schedule, SCHEDULE_FIELDS, schedules)
    _write(slate, PLAYER_FIELDS, players)
    result = reconcile_player_slate(schedule, slate, output, report)
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return result, rows, json.loads(report.read_text(encoding="utf-8"))


def test_matching_confirmed_skater_is_eligible_candidate(tmp_path):
    result, rows, report = _run(tmp_path, [_schedule()], [_player()])
    assert result["matched_player_rows"] == 1
    assert result["eligible_confirmed_skater_candidates"] == 1
    assert rows[0]["schedule_match_status"] == "MATCHED"
    assert rows[0]["eligible_sog_candidate"] == "true"
    assert report["betting_status"] == "NO_BET"


def test_team_pair_is_order_independent(tmp_path):
    _, rows, _ = _run(tmp_path, [_schedule()], [_player(team_abbrev="EDM", opponent_abbrev="VAN")])
    assert rows[0]["schedule_match_status"] == "MATCHED"


@pytest.mark.parametrize("player_changes, schedule_changes, expected", [
    ({"game_id": "2026020302"}, {}, "MISSING_GAME_ID_IN_SCHEDULE"),
    ({"team_abbrev": "CGY", "opponent_abbrev": "EDM"}, {}, "TEAM_PAIR_MISMATCH"),
    ({"event_start_utc": "2026-11-21T00:00:00Z"}, {}, "GAME_DATE_OR_EVENT_START_MISMATCH"),
])
def test_identity_and_timing_mismatches_are_not_eligible(tmp_path, player_changes, schedule_changes, expected):
    result, rows, _ = _run(tmp_path, [_schedule(**schedule_changes)], [_player(**player_changes)])
    assert result["eligible_confirmed_skater_candidates"] == 0
    assert rows[0]["eligible_sog_candidate"] == "false"
    assert expected in rows[0]["reconciliation_reason"]


def test_questionable_or_goalie_not_eligible_for_sog(tmp_path):
    players = [
        _player(player_id="8470001", participation_status="QUESTIONABLE"),
        _player(player_id="8470002", position_group="goalies"),
    ]
    result, rows, _ = _run(tmp_path, [_schedule()], players)
    assert result["matched_player_rows"] == 2
    assert result["eligible_confirmed_skater_candidates"] == 0
    assert all(row["eligible_sog_candidate"] == "false" for row in rows)


def test_schedule_not_future_or_not_ok_not_eligible(tmp_path):
    _, rows, _ = _run(tmp_path, [_schedule(game_state="LIVE")], [_player()])
    assert rows[0]["schedule_match_status"] == "MATCHED"
    assert rows[0]["eligible_sog_candidate"] == "false"


def test_empty_player_slate_is_valid_no_bet(tmp_path):
    result, rows, report = _run(tmp_path, [_schedule()], [])
    assert rows == []
    assert result["status"] == "NO_PLAYER_SLATE_DATA"
    assert report["betting_status"] == "NO_BET"


def test_duplicate_schedule_game_id_is_rejected(tmp_path):
    schedule, slate = tmp_path / "schedule.csv", tmp_path / "players.csv"
    _write(schedule, SCHEDULE_FIELDS, [_schedule(), _schedule()])
    _write(slate, PLAYER_FIELDS, [_player()])
    with pytest.raises(ValueError, match="duplicate game_id"):
        reconcile_player_slate(schedule, slate, tmp_path / "out.csv", tmp_path / "report.json")


def test_duplicate_player_game_is_rejected(tmp_path):
    schedule, slate = tmp_path / "schedule.csv", tmp_path / "players.csv"
    _write(schedule, SCHEDULE_FIELDS, [_schedule()])
    _write(slate, PLAYER_FIELDS, [_player(), _player(source_record_id="lineup-2")])
    with pytest.raises(ValueError, match="duplicate game/player"):
        reconcile_player_slate(schedule, slate, tmp_path / "out.csv", tmp_path / "report.json")


def test_schedule_captured_after_player_source_matches_identity_but_is_reported(tmp_path):
    result, rows, report = _run(
        tmp_path,
        [_schedule(observed_at_utc="2026-11-20T16:00:00Z")],
        [_player(observed_at_utc="2026-11-20T15:00:00Z")],
    )
    assert result["matched_player_rows"] == 1
    assert result["eligible_confirmed_skater_candidates"] == 1
    assert rows[0]["schedule_match_status"] == "MATCHED"
    assert rows[0]["reconciliation_reason"] == (
        "SCHEDULE_IDENTITY_MATCH_SCHEDULE_CAPTURED_AFTER_PLAYER_SOURCE"
    )
    assert report["schedule_captured_after_player_source_rows"] == 1
    assert any("does not prove the schedule was available" in item for item in report["limitations"])

 
def test_past_schedule_rows_are_retained_for_identity_but_never_eligible(tmp_path):
    result, rows, report = _run(
        tmp_path,
        [_schedule(
            observed_at_utc="2026-11-21T18:06:03Z",
            event_start_utc="2026-11-20T23:00:00Z",
            game_state="FINAL",
        )],
        [_player()],
    )
    assert result["matched_player_rows"] == 1
    assert result["eligible_confirmed_skater_candidates"] == 0
    assert rows[0]["schedule_match_status"] == "MATCHED"
    assert rows[0]["eligible_sog_candidate"] == "false"
    assert any("past or in-progress" in item for item in report["limitations"])


def test_future_game_state_with_past_event_time_is_not_eligible(tmp_path):
    _, rows, _ = _run(
        tmp_path,
        [_schedule(
            observed_at_utc="2026-11-21T18:06:03Z",
            event_start_utc="2026-11-20T23:00:00Z",
            game_state="FUT",
        )],
        [_player()],
    )
    assert rows[0]["schedule_match_status"] == "MATCHED"
    assert rows[0]["eligible_sog_candidate"] == "false"
