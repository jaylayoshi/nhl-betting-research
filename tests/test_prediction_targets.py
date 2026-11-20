import csv
import json

import pytest

from nhl_research.prediction_targets import build_prediction_targets


FIELDS = [
    "game_id", "game_date", "season", "game_type", "player_id", "player_name",
    "position_group", "team_abbrev", "opponent_abbrev", "venue",
    "target_shots_on_goal", "target_saves",
]


def _write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _row(game_id, player_id, group, shots="", saves=""):
    return {
        "game_id": str(game_id), "game_date": "2025-01-01", "season": "20242025",
        "game_type": "2", "player_id": str(player_id), "player_name": f"P{player_id}",
        "position_group": group, "team_abbrev": "BOS", "opponent_abbrev": "NYR",
        "venue": "home", "target_shots_on_goal": shots, "target_saves": saves,
    }


def test_builds_inclusive_labels_and_preserves_missing_and_inapplicable(tmp_path):
    source = tmp_path / "features.csv"
    _write(source, [
        _row(1, 10, "forwards", shots="3"),
        _row(2, 11, "defense", shots=""),
        _row(3, 12, "goalies", saves="28"),
        _row(4, 13, "goalies", saves=""),
    ])
    output = tmp_path / "targets.csv"
    metadata_path = tmp_path / "targets.json"

    result = build_prediction_targets(source, output, metadata_path)
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    by_player = {row["player_id"]: row for row in rows}

    assert by_player["10"]["target_observed"] == "3"
    assert by_player["11"]["target_observed"] == ""
    assert by_player["12"]["target_observed"] == "28"
    assert by_player["13"]["target_observed"] == ""
    assert by_player["10"]["label_sog_2plus"] == "1"
    assert by_player["10"]["label_sog_3plus"] == "1"
    assert by_player["10"]["label_sog_4plus"] == "0"
    assert by_player["10"]["label_saves_25plus"] == ""
    assert by_player["11"]["label_sog_2plus"] == ""
    assert by_player["12"]["label_saves_25plus"] == "1"
    assert by_player["12"]["label_saves_28plus"] == "1"
    assert by_player["12"]["label_saves_30plus"] == "0"
    assert by_player["13"]["label_saves_25plus"] == ""

    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert metadata["targets"]["sog_3plus"]["positive"] == 1
    assert metadata["targets"]["sog_3plus"]["missing"] == 1
    assert metadata["targets"]["saves_28plus"]["positive"] == 1
    assert metadata["targets"]["saves_28plus"]["missing"] == 1
    assert metadata["betting_status"] == "NO_BET"
    assert result["rows"] == 4
    assert result["target_count"] == 6


def test_rejects_duplicate_player_game_and_invalid_counts(tmp_path):
    source = tmp_path / "features.csv"
    duplicate = _row(1, 10, "forwards", shots="2")
    _write(source, [duplicate, duplicate])
    with pytest.raises(ValueError, match="duplicate player-game"):
        build_prediction_targets(source, tmp_path / "targets.csv")

    _write(source, [_row(2, 11, "goalies", saves="25.5")])
    with pytest.raises(ValueError, match="non-negative integer"):
        build_prediction_targets(source, tmp_path / "targets.csv")
