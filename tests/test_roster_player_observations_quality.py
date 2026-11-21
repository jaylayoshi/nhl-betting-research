import csv
import json

import pytest

from nhl_research.roster_player_observations import normalize_roster_player_observations
from nhl_research.roster_player_observations_quality import audit_roster_player_observations


FIELDS = [
    "captured_at_utc", "game_id", "game_date", "event_start_utc",
    "team_abbrev", "opponent_abbrev", "roster_spots_status",
    "listed_player_ids_json", "listed_player_details_json",
    "snapshot_id", "payload_sha256", "source_url", "participation_confirmation",
]


def _source_row(status="AVAILABLE", ids="[101, 102]", details=None, sid="1"):
    if details is None:
        details = [
            {"player_id": 101, "player_name": "Example Skater", "team_id": 23,
             "position_code": "C", "sweater_number": 12},
            {"player_id": 102, "player_name": "Example Goalie", "team_id": 23,
             "position_code": "G", "sweater_number": 30},
        ] if status == "AVAILABLE" and ids != "[]" else []
    return {
        "captured_at_utc": "2026-11-21T12:00:00Z",
        "game_id": "2026020301", "game_date": "2026-11-21",
        "event_start_utc": "2026-11-21T23:00:00Z",
        "team_abbrev": "VAN", "opponent_abbrev": "EDM",
        "roster_spots_status": status,
        "listed_player_ids_json": "" if status == "NOT_YET_AVAILABLE" else ids,
        "listed_player_details_json": "" if status == "NOT_YET_AVAILABLE" else json.dumps(details),
        "snapshot_id": sid, "payload_sha256": "a" * 64,
        "source_url": "https://api-web.nhle.com/v1/gamecenter/2026020301/play-by-play",
        "participation_confirmation": "NOT_ESTABLISHED",
    }


def _write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _run(tmp_path, source_rows):
    history = tmp_path / "history.csv"
    output = tmp_path / "observations.csv"
    normalized_report = tmp_path / "normalized.json"
    quality_report = tmp_path / "quality.json"
    _write(history, FIELDS, source_rows)
    normalize_roster_player_observations(history, output, normalized_report)
    return audit_roster_player_observations(history, output, quality_report), output


def test_quality_audit_passes_populated_and_empty_sources(tmp_path):
    rows = [_source_row(), _source_row(status="AVAILABLE", ids="[]", sid="2"),
            _source_row(status="NOT_YET_AVAILABLE", sid="3")]
    report, output = _run(tmp_path, rows)
    assert report["status"] == "PASSED"
    assert report["error_count"] == 0
    assert report["normalized_player_observation_rows"] == 2
    assert report["explicit_empty_roster_observations"] == 1
    assert report["roster_field_missing_observations"] == 1


def test_quality_audit_rejects_changed_player_identity(tmp_path):
    report, output = _run(tmp_path, [_source_row()])
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    rows[0]["player_id"] = "999"
    _write(output, list(rows[0]), rows)
    history = tmp_path / "history.csv"
    quality = audit_roster_player_observations(history, output, tmp_path / "q.json")
    assert quality["status"] == "FAILED"
    assert any("reconcile" in item for item in quality["errors"])


def test_quality_audit_rejects_participation_upgrade(tmp_path):
    report, output = _run(tmp_path, [_source_row()])
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    rows[0]["participation_confirmation"] = "CONFIRMED"
    _write(output, list(rows[0]), rows)
    quality = audit_roster_player_observations(
        tmp_path / "history.csv", output, tmp_path / "q.json"
    )
    assert quality["status"] == "FAILED"
    assert any("NOT_ESTABLISHED" in item for item in quality["errors"])


def test_quality_audit_rejects_non_utc_timestamp(tmp_path):
    _, output = _run(tmp_path, [_source_row()])
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    rows[0]["captured_at_utc"] = "2026-11-21T12:00:00"
    _write(output, list(rows[0]), rows)
    quality = audit_roster_player_observations(
        tmp_path / "history.csv", output, tmp_path / "q.json"
    )
    assert quality["status"] == "FAILED"
    assert any("explicitly be UTC" in item for item in quality["errors"])


def test_quality_audit_rejects_duplicate_player_snapshot(tmp_path):
    _, output = _run(tmp_path, [_source_row()])
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    rows.append(rows[0].copy())
    _write(output, list(rows[0]), rows)
    quality = audit_roster_player_observations(
        tmp_path / "history.csv", output, tmp_path / "q.json"
    )
    assert quality["status"] == "FAILED"
    assert any("duplicate snapshot" in item for item in quality["errors"])



def test_header_only_export_is_valid_and_schema_is_still_checked(tmp_path):
    report, output = _run(tmp_path, [])
    assert report["status"] == "PASSED"
    assert report["normalized_player_observation_rows"] == 0

    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    _write(output, ["wrong_column"], rows)
    quality = audit_roster_player_observations(
        tmp_path / "history.csv", output, tmp_path / "q.json"
    )
    assert quality["status"] == "FAILED"
    assert any("schema" in item for item in quality["errors"])
