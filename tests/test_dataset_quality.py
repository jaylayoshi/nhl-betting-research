import csv
import pytest
from nhl_research.dataset_quality import audit_player_games


FIELDS = [
    "game_id", "game_date", "season", "game_type", "team_side", "team_abbrev",
    "player_id", "player_name", "position_group", "goals", "assists", "points",
    "shots_on_goal", "hits", "blocked_shots", "plus_minus", "toi", "saves",
    "shots_against", "save_pctg", "goals_against",
]


def _row(**overrides):
    row = {
        "game_id": "2024020001", "game_date": "2024-10-04", "season": "20242025",
        "game_type": "2", "team_side": "home", "team_abbrev": "BUF",
        "player_id": "8470001", "player_name": "Example Player", "position_group": "forwards",
        "goals": "1", "assists": "2", "points": "3", "shots_on_goal": "4",
        "hits": "1", "blocked_shots": "0", "plus_minus": "1", "toi": "18:42",
        "saves": "", "shots_against": "", "save_pctg": "", "goals_against": "",
    }
    row.update(overrides)
    return row


def _write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def test_audit_passes_two_sides_and_preserves_missing_as_warnings(tmp_path):
    path = tmp_path / "players.csv"
    _write(path, [_row(), _row(team_side="away", team_abbrev="NJD", player_id="8470002")])
    report = audit_player_games(path)
    assert report["passed"] is True
    assert report["rows_checked"] == 2
    assert report["unique_games"] == 1
    assert report["missing_values_by_field"]["saves"] == 2
    assert any("were not converted to zero" in warning for warning in report["warnings"])


def test_audit_rejects_duplicate_player_game_rows(tmp_path):
    path = tmp_path / "players.csv"
    row = _row()
    _write(path, [row, row.copy()])
    report = audit_player_games(path)
    assert report["passed"] is False
    assert any("duplicate player-game" in error for error in report["errors"])


def test_audit_rejects_game_missing_away_team(tmp_path):
    path = tmp_path / "players.csv"
    _write(path, [_row()])
    report = audit_player_games(path)
    assert report["passed"] is False
    assert any("both home and away" in error for error in report["errors"])


@pytest.mark.parametrize("overrides, message", [
    ({"points": "9"}, "points must equal"),
    ({"goals": "5", "points": "7"}, "goals cannot exceed"),
    ({"shots_on_goal": "-1"}, "non-negative whole number"),
    ({"save_pctg": "1.5"}, "between 0 and 1"),
    ({"toi": "not-time"}, "toi must use"),
    ({"game_date": "not-a-date"}, "game_date must be"),
])
def test_audit_rejects_invalid_stat_values(tmp_path, overrides, message):
    path = tmp_path / "players.csv"
    _write(path, [_row(**overrides), _row(team_side="away", team_abbrev="NJD", player_id="8470002")])
    report = audit_player_games(path)
    assert report["passed"] is False
    assert any(message in error for error in report["errors"])


def test_audit_rejects_missing_required_column(tmp_path):
    path = tmp_path / "players.csv"
    with path.open("w", encoding="utf-8") as handle:
        handle.write("game_id,player_id\n2024020001,8470001\n")
    with pytest.raises(ValueError, match="missing required columns"):
        audit_player_games(path)
