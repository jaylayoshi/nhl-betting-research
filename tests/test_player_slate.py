import csv
import pytest

from nhl_research.player_slate import audit_player_slate, REQUIRED_FIELDS


def _write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=REQUIRED_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _row(**overrides):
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


def test_empty_template_is_valid_and_no_bet(tmp_path):
    source, output, report = (tmp_path / name for name in ("in.csv", "out.csv", "report.json"))
    _write(source, [])
    result = audit_player_slate(source, output, report)
    assert result["input_rows"] == 0
    assert result["status"] == "NO_PLAYER_SLATE_DATA"
    assert result["betting_status"] == "NO_BET"


def test_confirmed_skater_is_counted_as_candidate_not_pick(tmp_path):
    source, output, report = (tmp_path / name for name in ("in.csv", "out.csv", "report.json"))
    _write(source, [_row()])
    result = audit_player_slate(source, output, report)
    assert result["confirmed_player_rows"] == 1
    assert result["eligible_sog_candidate_rows"] == 1
    assert result["betting_status"] == "NO_BET"


@pytest.mark.parametrize("overrides, message", [
    ({"observed_at_utc": "2026-11-20T23:00:00Z"}, "must precede"),
    ({"observed_at_utc": "2026-11-20T15:00:00"}, "explicitly use UTC"),
    ({"participation_status": "MAYBE"}, "invalid participation_status"),
    ({"team_abbrev": "VAN", "opponent_abbrev": "VAN"}, "must differ"),
    ({"player_id": "0"}, "must be positive"),
])
def test_invalid_player_slate_rows_are_rejected(tmp_path, overrides, message):
    source, output, report = (tmp_path / name for name in ("in.csv", "out.csv", "report.json"))
    _write(source, [_row(**overrides)])
    with pytest.raises(ValueError, match=message):
        audit_player_slate(source, output, report)


def test_duplicate_game_player_is_rejected(tmp_path):
    source, output, report = (tmp_path / name for name in ("in.csv", "out.csv", "report.json"))
    _write(source, [_row(), _row(source_record_id="lineup-2")])
    with pytest.raises(ValueError, match="duplicate"):
        audit_player_slate(source, output, report)


def test_questionable_player_is_not_confirmed_candidate(tmp_path):
    source, output, report = (tmp_path / name for name in ("in.csv", "out.csv", "report.json"))
    _write(source, [_row(participation_status="QUESTIONABLE")])
    result = audit_player_slate(source, output, report)
    assert result["confirmed_player_rows"] == 0
    assert result["eligible_sog_candidate_rows"] == 0
