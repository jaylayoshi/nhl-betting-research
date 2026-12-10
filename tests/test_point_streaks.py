import csv
import json

import pytest

from nhl_research.point_streaks import build_point_streak_report

FIELDS = [
    "game_id", "game_date", "season", "game_type", "team_side", "team_abbrev",
    "player_id", "player_name", "position_group", "played", "toi",
    "goals", "assists", "points", "shots_on_goal", "hits", "blocked_shots", "plus_minus",
    "saves", "shots_against", "goals_against", "save_pctg",
]


def _row(game_id, day, *, points="1", goals="1", assists="0", player="8470001",
         group="forwards", played="true"):
    return {
        "game_id": str(game_id), "game_date": day, "season": "20262027", "game_type": "2",
        "team_side": "home", "team_abbrev": "VAN", "player_id": player,
        "player_name": "Sample Player", "position_group": group, "played": played, "toi": "18:00",
        "goals": goals, "assists": assists, "points": points, "shots_on_goal": "3",
        "hits": "1", "blocked_shots": "0", "plus_minus": "0",
        "saves": "", "shots_against": "", "goals_against": "", "save_pctg": "",
    }


def _write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _read(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_reports_current_drought_recent_windows_and_season_comparison(tmp_path):
    source = tmp_path / "players.csv"
    points = ["1", "0", "2", "0", "1", "0"]
    rows = [
        _row(i, f"2026-10-{i:02d}", points=value, goals=value, assists="0")
        for i, value in enumerate(points, start=1)
    ]
    _write(source, rows)

    output = tmp_path / "report"
    result = build_point_streak_report(source, output)
    report = _read(output / "point_streaks.csv")[0]

    assert result["skater_player_game_rows"] == 6
    assert report["current_point_streak_status"] == "POINT_DROUGHT_ACTIVE"
    assert report["current_point_streak_games"] == "1"
    assert report["points_total_last_5"] == "3.0"
    assert float(report["points_avg_last_5"]) == pytest.approx(0.6)
    assert report["points_sample_status_last_5"] == "FULL_WINDOW"
    assert report["points_sample_status_last_10"] == "INSUFFICIENT_SAMPLE"
    assert report["last_5_points_vs_season_average"] == "RECENTLY_BELOW_SEASON_AVERAGE"

    metadata = json.loads((output / "point_streak_report.json").read_text(encoding="utf-8"))
    assert metadata["betting_status"] == "NO_BET"
    assert "must not affect model probabilities" in metadata["limitations"][-1]


def test_reports_active_point_streak_across_latest_games(tmp_path):
    source = tmp_path / "players.csv"
    _write(source, [
        _row(1, "2026-10-01", points="0"),
        _row(2, "2026-10-02", points="1"),
        _row(3, "2026-10-03", points="2"),
        _row(4, "2026-10-04", points="1"),
    ])
    output = tmp_path / "report"
    build_point_streak_report(source, output)
    report = _read(output / "point_streaks.csv")[0]
    assert report["current_point_streak_status"] == "POINT_STREAK_ACTIVE"
    assert report["current_point_streak_games"] == "3"


def test_missing_latest_points_marks_current_streak_unavailable(tmp_path):
    source = tmp_path / "players.csv"
    _write(source, [
        _row(1, "2026-10-01", points="1"),
        _row(2, "2026-10-02", points=""),
    ])
    output = tmp_path / "report"
    build_point_streak_report(source, output)
    report = _read(output / "point_streaks.csv")[0]
    assert report["current_point_streak_status"] == "DATA_UNAVAILABLE"
    assert report["current_point_streak_games"] == ""


def test_goalies_are_excluded_from_point_streak_report(tmp_path):
    source = tmp_path / "goalies.csv"
    _write(source, [_row(1, "2026-10-01", group="goalies")])
    with pytest.raises(ValueError, match="No played skater rows"):
        build_point_streak_report(source, tmp_path / "report")
