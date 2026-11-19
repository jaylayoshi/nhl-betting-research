import csv
import json

from nhl_research import diagnose_player_game_events as diagnostic


FIELDS = [
    "game_id", "game_date", "player_id", "player_name", "position_group",
    "played", "goals", "shots_on_goal", "saves", "shots_against",
    "goals_against", "save_pctg",
]


def test_diagnose_events_fetches_only_affected_games_and_keeps_goal_details(tmp_path, monkeypatch):
    path = tmp_path / "players.csv"
    rows = [
        {
            "game_id": "2024020001", "game_date": "2024-10-04",
            "player_id": "8470001", "player_name": "Scorer",
            "position_group": "forwards", "played": "true", "goals": "1",
            "shots_on_goal": "0", "saves": "", "shots_against": "",
            "goals_against": "", "save_pctg": "",
        },
        {
            "game_id": "2024020001", "game_date": "2024-10-04",
            "player_id": "8470002", "player_name": "Goalie",
            "position_group": "goalies", "played": "true", "goals": "",
            "shots_on_goal": "", "saves": "20", "shots_against": "22",
            "goals_against": "3", "save_pctg": "0.909091",
        },
        {
            "game_id": "2024020002", "game_date": "2024-10-05",
            "player_id": "8470003", "player_name": "Normal",
            "position_group": "forwards", "played": "true", "goals": "1",
            "shots_on_goal": "1", "saves": "", "shots_against": "",
            "goals_against": "", "save_pctg": "",
        },
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    calls = []
    def fake_fetch(game_id):
        calls.append(game_id)
        return ({
            "id": game_id,
            "plays": [
                {"eventId": 7, "typeDescKey": "goal", "timeInPeriod": "12:34",
                 "details": {"scoringPlayerId": 8470001, "emptyNet": True}},
                {"eventId": 8, "typeDescKey": "shot-on-goal", "details": {}},
            ],
        }, "2026-11-19T12:00:00+00:00",
            f"https://api-web.nhle.com/v1/gamecenter/{game_id}/play-by-play")

    monkeypatch.setattr(diagnostic, "fetch_play_by_play", fake_fetch)
    report = diagnostic.diagnose_events(path)

    assert calls == [2024020001]
    assert report["games_requested"] == 1
    assert report["affected_rows"] == 2
    assert report["games"][0]["goal_event_count"] == 1
    assert report["games"][0]["goal_events"][0]["details"]["emptyNet"] is True
    assert report["games"][0]["goal_events"][0]["details"]["scoringPlayerId"] == 8470001
