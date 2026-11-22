import csv
import json

from nhl_research.pregame_features import build_pregame_features

FIELDS = [
    "game_id", "game_date", "season", "game_type", "team_side", "team_abbrev",
    "player_id", "player_name", "position_group", "played", "toi",
    "goals", "assists", "points", "shots_on_goal", "hits", "blocked_shots", "plus_minus",
    "saves", "shots_against", "goals_against", "save_pctg",
]


def _row(game_id, day, *, team, side, player, group="forwards", shots=2, goals=0, toi="18:00"):
    return {
        "game_id": str(game_id), "game_date": day, "season": "20242025", "game_type": "2",
        "team_side": side, "team_abbrev": team, "player_id": str(player),
        "player_name": f"Player {player}", "position_group": group, "played": "true",
        "toi": toi, "goals": str(goals), "assists": "0", "points": str(goals),
        "shots_on_goal": str(shots), "hits": "1", "blocked_shots": "0", "plus_minus": "0",
        "saves": "25" if group == "goalies" else "",
        "shots_against": "28" if group == "goalies" else "",
        "goals_against": "3" if group == "goalies" else "",
        "save_pctg": "0.8929" if group == "goalies" else "",
    }


def _write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _read(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_features_use_only_strictly_earlier_dates_and_separate_targets(tmp_path):
    source = tmp_path / "players.csv"
    rows = []
    # Target player appears in two games on the same date. Neither same-day game
    # may enter the other's features.
    rows += [
        _row(1, "2024-10-01", team="BOS", side="home", player=8470001, shots=4, goals=1),
        _row(1, "2024-10-01", team="NYR", side="away", player=8470002),
        _row(2, "2024-10-02", team="BOS", side="home", player=8470001, shots=1, goals=0),
        _row(2, "2024-10-02", team="TOR", side="away", player=8470003),
        _row(3, "2024-10-02", team="BOS", side="home", player=8470001, shots=5, goals=1),
        _row(3, "2024-10-02", team="MTL", side="away", player=8470004),
        _row(4, "2024-10-03", team="BOS", side="home", player=8470001, shots=3, goals=0),
        _row(4, "2024-10-03", team="NYR", side="away", player=8470005),
    ]
    _write(source, rows)
    output = tmp_path / "features.csv"
    metadata_path = tmp_path / "features.json"
    result = build_pregame_features(source, output, metadata_path)

    features = _read(output)
    bos = [row for row in features if row["player_id"] == "8470001"]
    assert len(bos) == 4

    game2 = next(row for row in bos if row["game_id"] == "2")
    assert game2["prior_games_available"] == "1"
    assert game2["overall_shots_on_goal_last5_games"] == "1"
    assert float(game2["overall_shots_on_goal_last5_avg"]) == 4.0
    assert game2["opponent_prior_games_available"] == "0"
    assert game2["target_shots_on_goal"] == "1.0"

    game3 = next(row for row in bos if row["game_id"] == "3")
    assert game3["prior_games_available"] == "1"
    assert float(game3["overall_shots_on_goal_last5_avg"]) == 4.0

    game4 = next(row for row in bos if row["game_id"] == "4")
    assert game4["prior_games_available"] == "3"
    assert float(game4["overall_shots_on_goal_last5_avg"]) == 10 / 3
    assert game4["opponent_prior_games_available"] == "1"

    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert metadata["betting_status"] == "NO_BET"
    assert any("strictly earlier" in item for item in metadata["leakage_controls"])
    assert result["feature_rows"] == 8


def test_goalie_features_are_separate_and_missing_values_stay_missing(tmp_path):
    source = tmp_path / "goalies.csv"
    rows = [
        _row(1, "2024-10-01", team="BOS", side="home", player=8470100,
             group="goalies", shots=0),
        _row(1, "2024-10-01", team="NYR", side="away", player=8470101),
        _row(2, "2024-10-02", team="BOS", side="home", player=8470100,
             group="goalies", shots=0),
        _row(2, "2024-10-02", team="TOR", side="away", player=8470102),
    ]
    rows[0]["saves"] = ""
    rows[0]["shots_against"] = ""
    rows[0]["goals_against"] = ""
    rows[1]["position_group"] = "forwards"
    rows[2]["saves"] = "27"
    rows[2]["shots_against"] = "30"
    rows[2]["goals_against"] = "3"
    _write(source, rows)

    output = tmp_path / "features.csv"
    build_pregame_features(source, output)
    goalie = next(row for row in _read(output) if row["player_id"] == "8470100" and row["game_id"] == "2")
    assert goalie["overall_saves_last5_games"] == "0"
    assert goalie["overall_saves_last5_avg"] == ""
    assert goalie["target_saves"] == "27.0"
    # Shared CSV columns exist for every row; skater-only values must be blank for goalies.
    assert goalie["overall_goals_last5_avg"] == ""
    assert goalie["target_save_pctg"] == "0.8929"


def test_rejects_empty_played_dataset(tmp_path):
    source = tmp_path / "empty.csv"
    _write(source, [])
    try:
        build_pregame_features(source, tmp_path / "features.csv")
    except ValueError as exc:
        assert "No played player-game rows" in str(exc)
    else:
        raise AssertionError("Expected empty played dataset to be rejected.")

def test_sog_per_60_and_toi_features_use_only_prior_valid_minutes(tmp_path):
    source = tmp_path / "players.csv"
    rows = [
        _row(1, "2024-10-01", team="BOS", side="home", player=8470200, shots=2, toi="10:00"),
        _row(1, "2024-10-01", team="NYR", side="away", player=8470201),
        _row(2, "2024-10-02", team="BOS", side="home", player=8470200, shots=2, toi="20:00"),
        _row(2, "2024-10-02", team="TOR", side="away", player=8470202),
        _row(3, "2024-10-03", team="BOS", side="home", player=8470200, shots=4, toi="30:00"),
        _row(3, "2024-10-03", team="MTL", side="away", player=8470203),
    ]
    _write(source, rows)
    output = tmp_path / "features.csv"
    build_pregame_features(source, output)
    target = next(
        row for row in _read(output)
        if row["player_id"] == "8470200" and row["game_id"] == "3"
    )
    assert target["overall_toi_seconds_last5_games"] == "2"
    assert float(target["overall_toi_seconds_last5_avg"]) == 900.0
    assert target["overall_shots_per_60_last5_games"] == "2"
    # Prior game rates: 12 and 6 SOG/60; equal-game mean=9, TOI-weighted=8.
    assert float(target["overall_shots_per_60_last5_avg"]) == 9.0
    assert float(target["overall_shots_per_60_last5_weighted_avg"]) == 8.0
    # The target game's 4 shots and 30 minutes must not enter its own features.
    assert float(target["overall_shots_on_goal_last5_avg"]) == 2.0
\n