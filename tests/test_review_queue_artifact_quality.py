import csv
import json

import pytest

from nhl_research.review_queue_artifact_quality import (
    IDENTITY_FIELDS,
    main,
    validate_review_queue,
)


def _write_queue(path, rows, fields=None):
    fields = fields or sorted(IDENTITY_FIELDS | {"review_status"})
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _row(**updates):
    row = {
        "matched_player_names": "Example Player",
        "matched_player_ids": "8480001",
        "matched_player_identity_details": (
            "Example Player [ID: 8480001] (EXACT_NAME_MATCH)"
        ),
        "identity_match_statuses": "EXACT_NAME_MATCH",
        "review_status": "UNREVIEWED",
    }
    row.update(updates)
    return row


def test_validates_empty_queue_with_required_headers(tmp_path):
    path = tmp_path / "empty.csv"
    _write_queue(path, [])
    assert validate_review_queue(path)["rows"] == 0


def test_validates_paired_player_identity_details(tmp_path):
    path = tmp_path / "queue.csv"
    _write_queue(path, [_row()])
    assert validate_review_queue(path)["rows"] == 1


def test_accepts_grouped_queue_without_review_status_column(tmp_path):
    path = tmp_path / "grouped.csv"
    fields = sorted(IDENTITY_FIELDS)
    row = {key: value for key, value in _row().items() if key in fields}
    _write_queue(path, [row], fields=fields)
    result = validate_review_queue(path, require_unreviewed_status=False)
    assert result["review_status_column"] == "IMPLICIT_QUEUE"
    assert result["rows"] == 1


def test_rejects_missing_identity_pairing_column(tmp_path):
    path = tmp_path / "queue.csv"
    fields = sorted((IDENTITY_FIELDS - {"matched_player_identity_details"}) | {"review_status"})
    row = {key: value for key, value in _row().items() if key in fields}
    _write_queue(path, [row], fields=fields)
    with pytest.raises(ValueError, match="matched_player_identity_details"):
        validate_review_queue(path)


def test_rejects_player_name_without_identity_details(tmp_path):
    path = tmp_path / "queue.csv"
    _write_queue(path, [_row(matched_player_identity_details="")])
    with pytest.raises(ValueError, match="without paired identity details"):
        validate_review_queue(path)


def test_rejects_reviewed_rows_in_unreviewed_queue(tmp_path):
    path = tmp_path / "queue.csv"
    _write_queue(path, [_row(review_status="REVIEWED")])
    with pytest.raises(ValueError, match="not marked UNREVIEWED"):
        validate_review_queue(path)


def test_rejects_missing_review_status_for_duplicate_queue(tmp_path):
    path = tmp_path / "queue.csv"
    fields = sorted(IDENTITY_FIELDS)
    row = {key: value for key, value in _row().items() if key in fields}
    _write_queue(path, [row], fields=fields)
    with pytest.raises(ValueError, match="review_status"):
        validate_review_queue(path, require_unreviewed_status=True)


def test_rejects_missing_artifact(tmp_path):
    with pytest.raises(ValueError, match="Missing review queue artifact"):
        validate_review_queue(tmp_path / "missing.csv")


def test_cli_validates_actual_queue_schema_and_writes_no_bet_report(tmp_path, monkeypatch):
    grouped = tmp_path / "grouped.csv"
    duplicates = tmp_path / "duplicates.csv"
    report = tmp_path / "quality.json"
    grouped_fields = sorted(IDENTITY_FIELDS)
    grouped_row = {key: value for key, value in _row().items() if key in grouped_fields}
    _write_queue(grouped, [grouped_row], fields=grouped_fields)
    _write_queue(duplicates, [], fields=sorted(IDENTITY_FIELDS | {"review_status"}))
    monkeypatch.setattr(
        "sys.argv",
        [
            "review_queue_artifact_quality",
            "--grouped", str(grouped),
            "--duplicate-source", str(duplicates),
            "--report", str(report),
        ],
    )

    assert main() == 0
    saved = json.loads(report.read_text(encoding="utf-8"))
    assert saved["status"] == "PASS"
    assert saved["artifact_count"] == 2
    assert [item["rows"] for item in saved["artifacts"]] == [1, 0]
    assert saved["artifacts"][0]["review_status_column"] == "IMPLICIT_QUEUE"
    assert saved["artifacts"][1]["review_status_column"] == "PRESENT"
    assert saved["evidence_ledger_modified"] is False
    assert saved["betting_status"] == "NO_BET"
