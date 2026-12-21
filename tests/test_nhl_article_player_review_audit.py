import csv
import json

import pytest

from nhl_research.nhl_article_player_mention_review_worksheet import REVIEW_FIELDS
from nhl_research.nhl_article_player_review_audit import (
    AUDIT_FIELDS, audit_article_player_reviews,
)


def _row(**updates):
    row = {field: "" for field in REVIEW_FIELDS}
    row.update({
        "source_record_id": "article-1:block-4",
        "candidate_category": "INJURY_OR_UNAVAILABLE_TEXT",
        "trigger_phrase": "Injured:",
        "source_text": "Example Player is out.",
        "matched_player_name": "Example Player",
        "matched_player_id": "8480001",
        "identity_match_status": "EXACT_NAME_MATCH",
        "review_status": "UNREVIEWED",
        "game_identity_status": "NOT_ESTABLISHED",
        "participation_status": "NOT_ESTABLISHED",
        "schedule_context_review_status": "UNREVIEWED",
    })
    row.update(updates)
    return row


def _run(tmp_path, rows):
    source = tmp_path / "worksheet.csv"
    with source.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    output = tmp_path / "audit.csv"
    report_path = tmp_path / "report.json"
    report = audit_article_player_reviews(source, output, report_path)
    with output.open(newline="", encoding="utf-8") as handle:
        audited = list(csv.DictReader(handle))
    return report, audited, json.loads(report_path.read_text(encoding="utf-8"))


def test_unreviewed_rows_remain_pending(tmp_path):
    report, rows, saved = _run(tmp_path, [_row()])
    assert rows[0]["audit_disposition"] == "PENDING_HUMAN_REVIEW"
    assert report["game_ids_assigned"] == 0
    assert report["participation_claims_created"] == 0
    assert report["evidence_ledger_modified"] is False
    assert saved["betting_status"] == "NO_BET"
    assert tuple(rows[0]) == AUDIT_FIELDS


def test_fully_reviewed_article_is_never_promotable(tmp_path):
    row = _row(
        review_status="REVIEWED",
        reviewer_identity_status="YES",
        reviewer_game_status="YES",
        reviewer_claim_support_status="YES",
        reviewer_article_temporal_context="CURRENT_CONTEXT",
        reviewer_notes="Reviewed source passage and exact player name.",
    )
    report, rows, _ = _run(tmp_path, [row])
    assert rows[0]["audit_disposition"] == "REVIEWED_SOURCE_CONTEXT_ONLY_NOT_PROMOTABLE"
    assert report["game_identity_claims_created"] == 0
    assert report["participation_claims_created"] == 0


def test_ambiguous_identity_is_held_even_if_reviewer_marks_yes(tmp_path):
    row = _row(
        identity_match_status="AMBIGUOUS_CURRENT_ROSTER_MATCH",
        review_status="REVIEWED",
        reviewer_identity_status="YES",
        reviewer_game_status="YES",
        reviewer_claim_support_status="YES",
        reviewer_article_temporal_context="CURRENT_CONTEXT",
        reviewer_notes="Reviewed.",
    )
    _, rows, _ = _run(tmp_path, [row])
    assert rows[0]["audit_disposition"] == "HELD_AMBIGUOUS_IDENTITY"


def test_no_or_unclear_review_check_is_held(tmp_path):
    row = _row(
        review_status="REVIEWED",
        reviewer_identity_status="YES",
        reviewer_game_status="UNCLEAR",
        reviewer_claim_support_status="YES",
        reviewer_article_temporal_context="CURRENT_CONTEXT",
        reviewer_notes="Game association unclear.",
    )
    _, rows, _ = _run(tmp_path, [row])
    assert rows[0]["audit_disposition"] == "HELD_REVIEW_CHECK_NOT_PASSED"


@pytest.mark.parametrize("updates, message", [
    ({"game_id": "2026020101"}, "cannot assign game_id"),
    ({"participation_status": "CONFIRMED"}, "cannot establish participation"),
    ({"review_status": "UNREVIEWED", "reviewer_identity_status": "YES"}, "unreviewed row contains"),
    ({"review_status": "REVIEWED", "reviewer_notes": "Reviewed"}, "requires all checklist values"),
])
def test_rejects_unsafe_or_incomplete_review_rows(tmp_path, updates, message):
    with pytest.raises(ValueError, match=message):
        _run(tmp_path, [_row(**updates)])


def test_historical_article_context_is_not_treated_as_current(tmp_path):
    row = _row(
        review_status="REVIEWED",
        reviewer_identity_status="YES",
        reviewer_game_status="YES",
        reviewer_claim_support_status="YES",
        reviewer_article_temporal_context="HISTORICAL_CONTEXT",
        reviewer_notes="Passage describes a prior season.",
    )
    _, rows, _ = _run(tmp_path, [row])
    assert rows[0]["audit_disposition"] == "REVIEWED_HISTORICAL_CONTEXT_NOT_CURRENT"


def test_unclear_article_temporal_context_is_held(tmp_path):
    row = _row(
        review_status="REVIEWED",
        reviewer_identity_status="YES",
        reviewer_game_status="YES",
        reviewer_claim_support_status="YES",
        reviewer_article_temporal_context="UNCLEAR",
        reviewer_notes="Passage timing is not explicit.",
    )
    _, rows, _ = _run(tmp_path, [row])
    assert rows[0]["audit_disposition"] == "HELD_TEMPORAL_CONTEXT_UNCLEAR"


def test_rejects_duplicate_mentions(tmp_path):
    row = _row()
    with pytest.raises(ValueError, match="duplicate mention identity"):
        _run(tmp_path, [row, row])
