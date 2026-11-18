import csv, json
import pytest
from nhl_research.player_games import export_player_games

def _document(game_id=2024020001, goals=1):
    player={"playerId":8470001,"name":{"default":"Example Player"},"position":"C","goals":goals,"assists":2,"points":goals+2,"sog":4,"hits":1,"blockedShots":0,"plusMinus":1,"toi":"18:42"}
    empty={"forwards":[],"defense":[],"goalies":[]}
    return {"source_url":f"https://api-web.nhle.com/v1/gamecenter/{game_id}/boxscore","payload":{"id":game_id,"gameDate":"2024-10-04","season":20242025,"gameType":2,
      "homeTeam":{"abbrev":"BUF"},"awayTeam":{"abbrev":"NJD"},
      "playerByGameStats":{"homeTeam":{"forwards":[player],"defense":[],"goalies":[]},"awayTeam":empty}}}

def test_export_creates_player_game_csv_and_maps_core_stats(tmp_path):
    archive=tmp_path/"archive"; archive.mkdir()
    (archive/"game.json").write_text(json.dumps(_document()),encoding="utf-8")
    output=tmp_path/"processed"/"players.csv"
    result=export_player_games(archive,output)
    assert result=={"archive_files_scanned":1,"boxscore_snapshots_processed":1,"non_boxscore_snapshots_skipped":0,"unique_games_exported":1,"player_game_rows_exported":1}
    with output.open(encoding="utf-8",newline="") as handle: rows=list(csv.DictReader(handle))
    assert rows[0]["player_id"]=="8470001"
    assert rows[0]["player_name"]=="Example Player"
    assert rows[0]["shots_on_goal"]=="4"
    assert rows[0]["toi"]=="18:42"\n    assert rows[0]["played"] == "True"\n    assert rows[0]["saves_method"] == "not_applicable"

def test_export_deduplicates_identical_snapshots_for_same_game(tmp_path):
    archive=tmp_path/"archive"; archive.mkdir(); document=json.dumps(_document())
    (archive/"a.json").write_text(document,encoding="utf-8"); (archive/"b.json").write_text(document,encoding="utf-8")
    result=export_player_games(archive,tmp_path/"players.csv")
    assert result["archive_files_scanned"]==2 and result["boxscore_snapshots_processed"]==2 and result["unique_games_exported"]==1 and result["player_game_rows_exported"]==1

def test_export_rejects_conflicting_boxscore_versions_for_same_game(tmp_path):
    archive=tmp_path/"archive"; archive.mkdir()
    (archive/"a.json").write_text(json.dumps(_document(goals=1)),encoding="utf-8")
    (archive/"b.json").write_text(json.dumps(_document(goals=2)),encoding="utf-8")
    with pytest.raises(ValueError,match="Conflicting archived boxscore versions"):
        export_player_games(archive,tmp_path/"players.csv")

def test_export_fails_on_malformed_archive_json(tmp_path):
    archive=tmp_path/"archive"; archive.mkdir(); (archive/"bad.json").write_text("{bad",encoding="utf-8")
    with pytest.raises(ValueError,match="Cannot read archive file"):
        export_player_games(archive,tmp_path/"players.csv")

def test_export_skips_schedule_and_scoreboard_snapshots(tmp_path):
    archive=tmp_path/"archive"; archive.mkdir()
    (archive/"schedule.json").write_text(json.dumps({"source_url":"https://api-web.nhle.com/v1/schedule/now","payload":{"gameWeek":[]}}),encoding="utf-8")
    (archive/"score.json").write_text(json.dumps({"source_url":"https://api-web.nhle.com/v1/score/now","payload":{"games":[]}}),encoding="utf-8")
    (archive/"boxscore.json").write_text(json.dumps(_document()),encoding="utf-8")
    result=export_player_games(archive,tmp_path/"players.csv")
    assert result["archive_files_scanned"]==3
    assert result["boxscore_snapshots_processed"]==1
    assert result["non_boxscore_snapshots_skipped"]==2
    assert result["unique_games_exported"]==1
    assert result["player_game_rows_exported"]==1

def test_export_rejects_archive_record_without_source_url(tmp_path):
    archive=tmp_path/"archive"; archive.mkdir()
    document=_document(); del document["source_url"]
    (archive/"missing-url.json").write_text(json.dumps(document),encoding="utf-8")
    with pytest.raises(ValueError,match="missing source_url"):
        export_player_games(archive,tmp_path/"players.csv")


def test_export_derives_saves_for_goalie_who_played(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    goalie = {
        "playerId": 8470002, "name": {"default": "Goalie Example"}, "position": "G",
        "toi": "60:00", "shifts": 0, "shotsAgainst": 30, "goalsAgainst": 2,
        "savePctg": 28 / 30,
    }
    document = _document()
    document["payload"]["playerByGameStats"]["homeTeam"]["forwards"] = []
    document["payload"]["playerByGameStats"]["homeTeam"]["goalies"] = [goalie]
    (archive / "game.json").write_text(json.dumps(document), encoding="utf-8")
    output = tmp_path / "players.csv"
    export_player_games(archive, output)
    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    goalie_row = next(row for row in rows if row["position_group"] == "goalies")
    assert goalie_row["played"] == "True"
    assert goalie_row["saves"] == "28"
    assert goalie_row["saves_method"] == "derived"


def test_export_leaves_saves_blank_for_goalie_who_did_not_play(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    goalie = {
        "playerId": 8470002, "name": {"default": "Backup Goalie"}, "position": "G",
        "toi": "00:00", "shifts": 0, "shotsAgainst": 0, "goalsAgainst": 0,
        "savePctg": 0.0,
    }
    document = _document()
    document["payload"]["playerByGameStats"]["homeTeam"]["forwards"] = []
    document["payload"]["playerByGameStats"]["homeTeam"]["goalies"] = [goalie]
    (archive / "game.json").write_text(json.dumps(document), encoding="utf-8")
    output = tmp_path / "players.csv"
    export_player_games(archive, output)
    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    goalie_row = next(row for row in rows if row["position_group"] == "goalies")
    assert goalie_row["played"] == "False"
    assert goalie_row["saves"] == ""
    assert goalie_row["saves_method"] == "not_applicable"
