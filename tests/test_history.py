import json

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


def _fetchers():
    def schedule_fetcher(day):
        return _schedule(), "2026-11-18T12:00:00+00:00", "https://api-web.nhle.com/v1/schedule/" + day

    def boxscore_fetcher(game_id):
        assert game_id == 2024020001
        return (
            {"id": game_id, "playerByGameStats": {}},
            "2026-11-18T12:01:00+00:00",
            f"https://api-web.nhle.com/v1/gamecenter/{game_id}/boxscore",
        )

    return schedule_fetcher, boxscore_fetcher


def test_ingestion_captures_only_completed_games_and_is_idempotent(tmp_path):
    schedule_fetcher, boxscore_fetcher = _fetchers()
    database = tmp_path / "history.sqlite3"
    kwargs = dict(database_path=database, archive_dir=tmp_path / "archive",
                  schedule_fetcher=schedule_fetcher, boxscore_fetcher=boxscore_fetcher)

    first = ingest_completed_games("2024-10-04", "2024-10-04", **kwargs)
    second = ingest_completed_games("2024-10-04", "2024-10-04", **kwargs)

    assert first == {"completed_games_found": 1, "snapshots_inserted": 1, "unchanged_snapshots_skipped": 0}
    assert second == {"completed_games_found": 1, "snapshots_inserted": 0, "unchanged_snapshots_skipped": 1}


def test_ingestion_deduplicates_against_archive_when_database_is_fresh(tmp_path):
    schedule_fetcher, boxscore_fetcher = _fetchers()
    archive = tmp_path / "archive"
    archive.mkdir()
    payload = {"id": 2024020001, "playerByGameStats": {}}
    from nhl_research.validation import payload_sha256

    document = {
        "source_url": "https://api-web.nhle.com/v1/gamecenter/2024020001/boxscore",
        "payload_sha256": payload_sha256(payload),
    }
    (archive / "existing.json").write_text(json.dumps(document), encoding="utf-8")

    result = ingest_completed_games(
        "2024-10-04", "2024-10-04",
        database_path=tmp_path / "fresh.sqlite3",
        archive_dir=archive,
        schedule_fetcher=schedule_fetcher,
        boxscore_fetcher=boxscore_fetcher,
    )

    assert result == {"completed_games_found": 1, "snapshots_inserted": 0, "unchanged_snapshots_skipped": 1}


def test_ingestion_rejects_malformed_archive_instead_of_ignoring_it(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "broken.json").write_text("{not valid json", encoding="utf-8")
    schedule_fetcher, boxscore_fetcher = _fetchers()

    with pytest.raises(ValueError, match="Cannot safely inspect"):
        ingest_completed_games(
            "2024-10-04", "2024-10-04",
            database_path=tmp_path / "fresh.sqlite3",
            archive_dir=archive,
            schedule_fetcher=schedule_fetcher,
            boxscore_fetcher=boxscore_fetcher,
        )


def test_ingestion_rejects_reversed_dates():
    with pytest.raises(ValueError, match="on or after"):
        ingest_completed_games("2024-10-05", "2024-10-04")


def test_ingestion_rejects_ranges_over_31_days():
    with pytest.raises(ValueError, match="cannot exceed"):
        ingest_completed_games("2024-10-01", "2024-11-01")
