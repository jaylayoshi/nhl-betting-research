import csv
import json

import pytest

from nhl_research.review_queue_artifact_quality import (
    REQUIRED_FIELDS,
    main,
    validate_review_queue,
)


def _write_queue(path, rows, fields=None):
    fields = fields or sorted(REQUIRED_FIELDS)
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
    assert validate_review_queue(path) == {
        "path": str(path), "rows": 0, "status": "PASS"
    }


def test_validates_paired_player_identity_details(tmp_path):
    path = tmp_path / "queue.csv"
    _write_queue(path, [_row()])
    assert validate_review_queue(path)["rows"] == 1


def test_rejects_missing_identity_pairing_column(tmp_path):
    path = tmp_path / "queue.csv"
    fields = sorted(REQUIRED_FIELDS - {"matched_player_identity_details"})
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


def test_rejects_missing_artifact(tmp_path):
    with pytest.raises(ValueError, match="Missing review queue artifact"):
        validate_review_queue(tmp_path / "missing.csv")


def test_cli_validates_both_queues_and_writes_no_bet_report(tmp_path, monkeypatch):
    grouped = tmp_path / "grouped.csv"
    duplicates = tmp_path / "duplicates.csv"
    report = tmp_path / "quality.json"
    _write_queue(grouped, [_row()])
    _write_queue(duplicates, [])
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
    assert saved["evidence_ledger_modified"] is False
    assert saved["betting_status"] == "NO_BET"
