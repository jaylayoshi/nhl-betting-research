import csv
import json
import pytest

from nhl_research.player_performance import build_performance_reports

FIELDS = [
    "game_id", "game_date", "season", "game_type", "team_side", "team_abbrev",
    "player_id", "player_name", "position_group", "played", "toi",
    "goals", "assists", "points", "shots_on_goal", "hits", "blocked_shots", "plus_minus",
    "saves", "shots_against", "goals_against", "save_pctg",
]


def _row(game_id, day, *, side="home", team="BOS", player="8470001",
         group="forwards", played="true", toi="18:00", **stats):
    row = {
        "game_id": str(game_id), "game_date": day, "season": "20242025", "game_type": "2",
        "team_side": side, "team_abbrev": team, "player_id": player,
        "player_name": "Sample Player", "position_group": group, "played": played, "toi": toi,
        "goals": "1", "assists": "0", "points": "1", "shots_on_goal": "3",
        "hits": "2", "blocked_shots": "1", "plus_minus": "1",
        "saves": "", "shots_against": "", "goals_against": "", "save_pctg": "",
    }
    row.update({key: str(value) for key, value in stats.items()})
    return row


def _write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _read(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_builds_profiles_recent_form_and_venue_splits(tmp_path):
    source = tmp_path / "players.csv"
    rows = [
        _row(1, "2024-10-01", goals=0, points=0, shots_on_goal=1, team="BOS"),
        _row(2, "2024-10-02", side="away", team="NYR", goals=1, points=1, shots_on_goal=2),
        _row(3, "2024-10-03", goals=2, points=2, shots_on_goal=4),
        _row(4, "2024-10-04", side="away", team="NYR", goals=0, points=0, shots_on_goal=1),
        _row(5, "2024-10-05", goals=1, points=1, shots_on_goal=3),
        _row(6, "2024-10-06", played="false", toi="00:00", goals="", assists="", points="",
             shots_on_goal="", hits="", blocked_shots="", plus_minus=""),
    ]
    _write(source, rows)
    out = tmp_path / "reports"
    result = build_performance_reports(source, out)
    assert result["played_player_game_rows"] == 5
    profile = _read(out / "player_profiles.csv")[0]
    assert profile["games_played"] == "5"
    assert float(profile["avg_goals"]) == pytest.approx(0.8)
    assert float(profile["hit_rate_goals_1plus"]) == pytest.approx(0.6)
    assert profile["team_abbrevs"] == "BOS;NYR"
    recent = _read(out / "recent_form.csv")
    last_five = next(row for row in recent if row["window_games_requested"] == "5")
    last_ten = next(row for row in recent if row["window_games_requested"] == "10")
    assert last_five["games_in_window"] == "5"
    assert last_five["first_game_date"] == "2024-10-02"
    assert last_ten["games_in_window"] == "5"
    venue = _read(out / "venue_splits.csv")
    home = next(row for row in venue if row["venue"] == "home")
    away = next(row for row in venue if row["venue"] == "away")
    assert home["games_played"] == "3"
    assert away["games_played"] == "2"
    metadata = json.loads((out / "performance_report.json").read_text(encoding="utf-8"))
    assert metadata["betting_status"] == "NO_BET"


def test_goalie_save_percentage_is_weighted_by_shots(tmp_path):
    source = tmp_path / "goalies.csv"
    rows = [
        _row(1, "2024-10-01", group="goalies", player="8470002", toi="60:00",
             saves=9, shots_against=10, goals_against=1, save_pctg=0.9),
        _row(2, "2024-10-02", group="goalies", player="8470002", toi="60:00",
             saves=18, shots_against=20, goals_against=2, save_pctg=0.9),
    ]
    _write(source, rows)
    build_performance_reports(source, tmp_path / "reports")
    profile = _read(tmp_path / "reports" / "player_profiles.csv")[0]
    assert float(profile["avg_save_pctg_weighted"]) == pytest.approx(0.9)
    assert profile["games_played"] == "2"


def test_missing_values_are_excluded_not_converted_to_zero(tmp_path):
    source = tmp_path / "players.csv"
    _write(source, [_row(1, "2024-10-01", goals=1), _row(2, "2024-10-02", goals="")])
    build_performance_reports(source, tmp_path / "reports")
    profile = _read(tmp_path / "reports" / "player_profiles.csv")[0]
    assert profile["stat_games_goals"] == "1"
    assert float(profile["avg_goals"]) == pytest.approx(1.0)
    assert float(profile["hit_rate_goals_1plus"]) == pytest.approx(1.0)


def test_rejects_duplicate_played_player_game_rows(tmp_path):
    source = tmp_path / "players.csv"
    row = _row(1, "2024-10-01")
    _write(source, [row, row.copy()])
    with pytest.raises(ValueError, match="duplicate player-game"):
        build_performance_reports(source, tmp_path / "reports")


def test_rejects_invalid_played_row_date(tmp_path):
    source = tmp_path / "players.csv"
    _write(source, [_row(1, "not-a-date")])
    with pytest.raises(ValueError, match="invalid date or identifier"):
        build_performance_reports(source, tmp_path / "reports")


def test_rejects_missing_required_columns(tmp_path):
    source = tmp_path / "players.csv"
    source.write_text("game_id,player_id\n1,8470001\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing required columns"):
        build_performance_reports(source, tmp_path / "reports")


def test_rejects_dataset_with_no_played_rows(tmp_path):
    source = tmp_path / "players.csv"
    _write(source, [_row(1, "2024-10-01", played="false", toi="00:00")])
    with pytest.raises(ValueError, match="No played player-game rows"):
        build_performance_reports(source, tmp_path / "reports")
