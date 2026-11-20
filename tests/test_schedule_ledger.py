import csv
import json
import pytest

from nhl_research.schedule_ledger import (
    FIELDS, audit_schedule_payload, build_schedule_rows,
)


def _game(game_id=2026020301):
    return {
        "id": game_id,
        "startTimeUTC": "2026-11-21T03:00:00Z",
        "season": 20262027,
        "gameType": 2,
        "gameState": "FUT",
        "gameScheduleState": "OK",
        "homeTeam": {"id": 23, "abbrev": "VAN"},
        "awayTeam": {"id": 22, "abbrev": "EDM"},
        "venue": {"default": "Rogers Arena"},
    }


def _payload(games=None):
    return {"gameWeek": [{"date": "2026-11-20", "games": games or [_game()]}]}


def test_valid_schedule_flattens_game_and_preserves_observation_time():
    rows = build_schedule_rows(
        _payload(), "2026-11-20T18:00:00+00:00",
        "https://api-web.nhle.com/v1/schedule/now",
    )
    assert len(rows) == 1
    assert rows[0]["game_id"] == 2026020301
    assert rows[0]["game_date"] == "2026-11-20"
    assert rows[0]["event_start_utc"] == "2026-11-21T03:00:00Z"
    assert rows[0]["observed_at_utc"] == "2026-11-20T18:00:00Z"
    assert rows[0]["home_team_abbrev"] == "VAN"
    assert rows[0]["source_record_id"] == "2026020301"


def test_empty_schedule_is_valid():
    assert build_schedule_rows(
        {"gameWeek": [{"date": "2026-11-20", "games": []}]},
        "2026-11-20T18:00:00Z", "https://example.com/schedule",
    ) == []


@pytest.mark.parametrize("retrieved_at", [
    "2026-11-20T18:00:00",
    "2026-11-20T10:00:00-08:00",
])
def test_retrieval_timestamp_must_be_explicit_utc(retrieved_at):
    with pytest.raises(ValueError, match="UTC|timezone"):
        build_schedule_rows(_payload(), retrieved_at, "https://example.com/schedule")


def test_event_start_must_be_valid_utc():
    game = _game()
    game["startTimeUTC"] = "2026-11-21T03:00:00"
    with pytest.raises(ValueError, match="timezone"):
        build_schedule_rows(_payload([game]), "2026-11-20T18:00:00Z",
                            "https://example.com/schedule")


def test_duplicate_game_id_is_rejected_across_days():
    payload = {"gameWeek": [
        {"date": "2026-11-20", "games": [_game()]},
        {"date": "2026-11-21", "games": [_game()]},
    ]}
    with pytest.raises(ValueError, match="Duplicate"):
        build_schedule_rows(payload, "2026-11-20T18:00:00Z",
                            "https://example.com/schedule")


def test_missing_team_abbreviation_is_rejected():
    game = _game()
    game["homeTeam"] = {"id": 23}
    with pytest.raises(ValueError, match="home team abbreviation"):
        build_schedule_rows(_payload([game]), "2026-11-20T18:00:00Z",
                            "https://example.com/schedule")


def test_same_home_and_away_team_is_rejected():
    game = _game()
    game["awayTeam"]["abbrev"] = "VAN"
    with pytest.raises(ValueError, match="identical"):
        build_schedule_rows(_payload([game]), "2026-11-20T18:00:00Z",
                            "https://example.com/schedule")


def test_audit_writes_csv_and_no_bet_report(tmp_path):
    output, report = tmp_path / "schedule.csv", tmp_path / "report.json"
    result = audit_schedule_payload(
        _payload(), "2026-11-20T18:00:00Z",
        "https://api-web.nhle.com/v1/schedule/now", output, report,
    )
    assert result["audited_game_rows"] == 1
    assert result["status"] == "SCHEDULE_AUDITED"
    assert result["betting_status"] == "NO_BET"
    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert list(rows[0]) == list(FIELDS)
    assert rows[0]["game_id"] == "2026020301"
    saved_report = json.loads(report.read_text(encoding="utf-8"))
    assert saved_report["betting_status"] == "NO_BET"
    assert saved_report["audited_game_rows"] == 1
