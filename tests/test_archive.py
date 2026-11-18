import json

import pytest

from nhl_research.archive import export_snapshots
from nhl_research.storage import connect, save_snapshot


def test_export_writes_timestamped_json_and_skips_identical_existing_file(tmp_path):
    database = tmp_path / "snapshots.sqlite3"
    connection = connect(database)
    save_snapshot(
        connection,
        source="nhl_api",
        source_url="https://api-web.nhle.com/v1/score/now",
        retrieved_at="2026-11-18T12:00:00Z",
        payload={"games": []},
    )
    connection.close()

    output = tmp_path / "archive" / "raw"
    paths = export_snapshots(database, output)

    assert len(paths) == 1
    assert paths[0].exists()
    assert paths[0].parts[-4:-1] == ("2026", "11", "18")
    record = json.loads(paths[0].read_text(encoding="utf-8"))
    assert record["source"] == "nhl_api"
    assert record["retrieved_at"] == "2026-11-18T12:00:00+00:00"
    assert record["payload"] == {"games": []}

    assert export_snapshots(database, output) == []


def test_export_rejects_conflicting_existing_archive_file(tmp_path):
    database = tmp_path / "snapshots.sqlite3"
    connection = connect(database)
    save_snapshot(
        connection,
        source="nhl_api",
        source_url="https://api-web.nhle.com/v1/score/now",
        retrieved_at="2026-11-18T12:00:00Z",
        payload={"games": []},
    )
    connection.close()

    output = tmp_path / "archive" / "raw"
    paths = export_snapshots(database, output)
    paths[0].write_text("tampered\\n", encoding="utf-8")

    with pytest.raises(FileExistsError):
        export_snapshots(database, output)


def test_export_rejects_missing_database(tmp_path):
    with pytest.raises(FileNotFoundError):
        export_snapshots(tmp_path / "missing.sqlite3", tmp_path / "archive")
