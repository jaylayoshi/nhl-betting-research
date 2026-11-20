import csv

from nhl_research.pregame_features import build_pregame_features
from nhl_research.pregame_quality import audit_pregame_features

FIELDS = [
    "game_id", "game_date", "season", "game_type", "team_side", "team_abbrev",
    "player_id", "player_name", "position_group", "played", "toi",
    "goals", "assists", "points", "shots_on_goal", "hits", "blocked_shots", "plus_minus",
    "saves", "saves_method", "shots_against", "goals_against", "save_pctg",
]


def _row(game_id, day, *, team, side, player, group="forwards", shots=2, goals=0):
    return {
        "game_id": str(game_id), "game_date": day, "season": "20242025", "game_type": "2",
        "team_side": side, "team_abbrev": team, "player_id": str(player),
        "player_name": f"Player {player}", "position_group": group, "played": "true",
        "toi": "18:00", "goals": str(goals), "assists": "0", "points": str(goals),
        "shots_on_goal": str(shots), "hits": "1", "blocked_shots": "0", "plus_minus": "0",
        "saves": "25" if group == "goalies" else "",
        "saves_method": "source" if group == "goalies" else "not_applicable",
        "shots_against": "28" if group == "goalies" else "",
        "goals_against": "3" if group == "goalies" else "",
        "save_pctg": "0.892857" if group == "goalies" else "",
    }


def _write(path, rows, fields=FIELDS):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_audit_passes_for_valid_generated_dataset_and_detects_target_tampering(tmp_path):
    source = tmp_path / "players.csv"
    rows = [
        _row(1, "2024-10-01", team="BOS", side="home", player=8470001, shots=4, goals=1),
        _row(1, "2024-10-01", team="NYR", side="away", player=8470002),
        _row(2, "2024-10-02", team="BOS", side="home", player=8470001, shots=1),
        _row(2, "2024-10-02", team="TOR", side="away", player=8470003),
    ]
    _write(source, rows)
    features = tmp_path / "features.csv"
    metadata = tmp_path / "metadata.json"
    build_pregame_features(source, features, metadata)

    report = audit_pregame_features(features, source, metadata)
    assert report["passed"] is True, report["errors"]
    assert report["rows_checked"] == 4
    assert report["source_played_rows"] == 4
    assert report["errors"] == []
    assert report["betting_status"] == "NO_BET"

    with features.open(newline="", encoding="utf-8") as handle:
        feature_rows = list(csv.DictReader(handle))
        feature_fields = list(feature_rows[0])
    feature_rows[0]["target_shots_on_goal"] = "999"
    _write(features, feature_rows, feature_fields)

    failed = audit_pregame_features(features, source, metadata)
    assert failed["passed"] is False
    assert any("target_shots_on_goal does not match source outcome" in item for item in failed["errors"])


def test_audit_detects_duplicate_or_missing_feature_rows(tmp_path):
    source = tmp_path / "players.csv"
    rows = [
        _row(1, "2024-10-01", team="BOS", side="home", player=8470001),
        _row(1, "2024-10-01", team="NYR", side="away", player=8470002),
    ]
    _write(source, rows)
    features = tmp_path / "features.csv"
    build_pregame_features(source, features)

    with features.open(newline="", encoding="utf-8") as handle:
        feature_rows = list(csv.DictReader(handle))
        feature_fields = list(feature_rows[0])
    _write(features, [feature_rows[0], feature_rows[0]], feature_fields)

    report = audit_pregame_features(features, source)
    assert report["passed"] is False
    assert any("duplicate player-game feature key" in item for item in report["errors"])
    assert any("played source player-game rows are missing" in item for item in report["errors"])
