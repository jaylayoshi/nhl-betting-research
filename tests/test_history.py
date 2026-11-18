import pytest

from nhl_research.history import ingest_completed_games


def _schedule():
    return {
        "gameWeek": [
            {
                "date": "2024-10-04",
                "games": [
                    {"id": 2024020001, "gameState": "OFF"},
                    {"id": 2024020002, "gameState": "FUT"},
                ],
            }
        ]
    }


def test_ingestion_captures_only_completed_games_and_is_idempotent(tmp_path):
    calls = []

    def schedule_fetcher(day):
        calls.append(day)
        return _schedule(), "2026-11-18T12:00:00+00:00", "https://api-web.nhle.com/v1/schedule/" + day

    def boxscore_fetcher(game_id):
        assert game_id == 2024020001
        return (
            {"id": game_id, "playerByGameStats": {}},
            "2026-11-18T12:01:00+00:00",
            f"https://api-web.nhle.com/v1/gamecenter/{game_id}/boxscore",
        )

    database = tmp_path / "history.sqlite3"
    first = ingest_completed_games(
        "2024-10-04", "2024-10-04",
        database_path=database,
        schedule_fetcher=schedule_fetcher,
        boxscore_fetcher=boxscore_fetcher,
    )
    second = ingest_completed_games(
        "2024-10-04", "2024-10-04",
        database_path=database,
        schedule_fetcher=schedule_fetcher,
        boxscore_fetcher=boxscore_fetcher,
    )

    assert first == {
        "completed_games_found": 1,
        "snapshots_inserted": 1,
        "unchanged_snapshots_skipped": 0,
    }
    assert second == {
        "completed_games_found": 1,
        "snapshots_inserted": 0,
        "unchanged_snapshots_skipped": 1,
    }


def test_ingestion_rejects_reversed_dates():
    with pytest.raises(ValueError, match="on or after"):
        ingest_completed_games("2024-10-05", "2024-10-04")


def test_ingestion_rejects_ranges_over_31_days():
    with pytest.raises(ValueError, match="cannot exceed"):
        ingest_completed_games("2024-10-01", "2024-11-01")
