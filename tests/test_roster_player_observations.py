import csv
import json

import pytest

from nhl_research.roster_player_observations import normalize_roster_player_observations


FIELDS = [
    "captured_at_utc", "game_id", "game_date", "event_start_utc",
    "team_abbrev", "opponent_abbrev", "roster_spots_status",
    "listed_player_ids_json", "listed_player_details_json",
    "snapshot_id", "payload_sha256", "source_url", "participation_confirmation",
]


def _write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _row(status="AVAILABLE", ids="[101, 102]", details=None, team="VAN", sid="1"):
    if details is None:
        details = [
            {"player_id": 101, "player_name": "Example Skater", "team_id": 23,
             "position_code": "C", "sweater_number": 12},
            {"player_id": 102, "player_name": "Example Goalie", "team_id": 23,
             "position_code": "G", "sweater_number": 30},
        ] if status == "AVAILABLE" and ids != "[]" else []
    if status == "NOT_YET_AVAILABLE":
        ids = ""
        details_json = ""
    else:
        details_json = json.dumps(details)
    return {
        "captured_at_utc": "2026-11-21T12:00:00Z",
        "game_id": "2026020301", "game_date": "2026-11-21",
        "event_start_utc": "2026-11-21T23:00:00Z",
        "team_abbrev": team, "opponent_abbrev": "EDM",
        "roster_spots_status": status, "listed_player_ids_json": ids,
        "listed_player_details_json": details_json, "snapshot_id": sid,
        "payload_sha256": "a" * 64,
        "source_url": "https://api-web.nhle.com/v1/gamecenter/2026020301/play-by-play",
        "participation_confirmation": "NOT_ESTABLISHED",
    }


def _run(tmp_path, rows):
    source = tmp_path / "history.csv"
    _write(source, rows)
    return normalize_roster_player_observations(
        source, tmp_path / "players.csv", tmp_path / "report.json"
    )


def test_normalizes_one_row_per_player_and_preserves_provenance(tmp_path):
    report = _run(tmp_path, [_row()])
    with (tmp_path / "players.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 2
    assert rows[0]["player_id"] == "101"
    assert rows[0]["player_name"] == "Example Skater"
    assert rows[0]["position_group"] == "skaters"
    assert rows[1]["position_group"] == "goalies"
    assert rows[0]["snapshot_id"] == "1"
    assert rows[0]["payload_sha256"] == "a" * 64
    assert rows[0]["participation_confirmation"] == "NOT_ESTABLISHED"
    assert report["normalized_player_observation_rows"] == 2


def test_repeated_snapshots_preserve_repeated_observations(tmp_path):
    first = _row(sid="1")
    second = _row(sid="2")
    second["captured_at_utc"] = "2026-11-21T12:30:00Z"
    report = _run(tmp_path, [first, second])
    assert report["normalized_player_observation_rows"] == 4
    with (tmp_path / "players.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert {row["snapshot_id"] for row in rows} == {"1", "2"}


def test_missing_and_empty_roster_observations_create_no_player_rows(tmp_path):
    missing = _row(status="NOT_YET_AVAILABLE", ids="", details=[])
    empty = _row(status="AVAILABLE", ids="[]", details=[], sid="2")
    report = _run(tmp_path, [missing, empty])
    assert report["roster_field_missing_observations"] == 1
    assert report["explicit_empty_roster_observations"] == 1
    assert report["normalized_player_observation_rows"] == 0
    assert report["status"] == "NO_PLAYER_ROSTER_OBSERVATIONS"


def test_rejects_player_detail_ids_that_do_not_match_source_list(tmp_path):
    bad = _row()
    bad["listed_player_details_json"] = json.dumps([
        {"player_id": 999, "player_name": "Wrong", "team_id": 23,
         "position_code": "C", "sweater_number": 1}
    ])
    with pytest.raises(ValueError, match="exactly match"):
        _run(tmp_path, [bad])


def test_rejects_any_participation_upgrade(tmp_path):
    bad = _row()
    bad["participation_confirmation"] = "CONFIRMED"
    with pytest.raises(ValueError, match="NOT_ESTABLISHED"):
        _run(tmp_path, [bad])


def test_rejects_duplicate_team_observation(tmp_path):
    row = _row()
    with pytest.raises(ValueError, match="duplicate team observation"):
        _run(tmp_path, [row, row])
