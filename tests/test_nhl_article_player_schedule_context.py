import csv
import json

import pytest

from nhl_research.nhl_article_player_schedule_context import build_article_schedule_context


MENTION_FIELDS = [
    "captured_at_utc", "article_url", "source_record_id",
    "matched_player_name", "matched_player_id", "matched_team_abbrev",
    "identity_match_status", "review_status", "game_identity_status",
    "participation_status",
]
SCHEDULE_FIELDS = [
    "observed_at_utc", "event_start_utc", "game_id",
    "home_team_abbrev", "away_team_abbrev", "source_url",
]


def _write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _mention(**updates):
    row = {
        "captured_at_utc": "2026-11-23T18:00:00Z",
        "article_url": "https://www.nhl.com/news/example",
        "source_record_id": "article-block-1",
        "matched_player_name": "Example Player",
        "matched_player_id": "8480001",
        "matched_team_abbrev": "BOS",
        "identity_match_status": "EXACT_NAME_MATCH",
        "review_status": "UNREVIEWED",
        "game_identity_status": "NOT_ESTABLISHED",
        "participation_status": "NOT_ESTABLISHED",
    }
    row.update(updates)
    return row


def _game(**updates):
    row = {
        "observed_at_utc": "2026-11-23T17:59:00Z",
        "event_start_utc": "2026-11-24T00:00:00Z",
        "game_id": "2026020001",
        "home_team_abbrev": "BOS",
        "away_team_abbrev": "NYR",
        "source_url": "https://api-web.nhle.com/v1/schedule/now",
    }
    row.update(updates)
    return row


def _run(tmp_path, mentions, games):
    mention_path = tmp_path / "mentions.csv"
    schedule_path = tmp_path / "schedule.csv"
    output_path = tmp_path / "context.csv"
    report_path = tmp_path / "report.json"
    _write(mention_path, MENTION_FIELDS, mentions)
    _write(schedule_path, SCHEDULE_FIELDS, games)
    report = build_article_schedule_context(
        mention_path, schedule_path, output_path, report_path
    )
    with output_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    saved_report = json.loads(report_path.read_text(encoding="utf-8"))
    return report, rows, saved_report


def test_future_team_game_is_only_a_review_hint(tmp_path):
    report, rows, saved = _run(tmp_path, [_mention()], [_game()])
    assert report["output_rows"] == 1
    assert rows[0]["schedule_context_status"] == "TEAM_HAS_UPCOMING_SCHEDULED_GAME"
    assert rows[0]["candidate_team_game_count"] == "1"
    assert rows[0]["candidate_team_game_ids"] == "2026020001"
    assert rows[0]["schedule_context_review_status"] == "UNREVIEWED"
    assert rows[0]["game_identity_status"] == "NOT_ESTABLISHED"
    assert rows[0]["participation_status"] == "NOT_ESTABLISHED"
    assert saved["specific_game_assignments"] == 0
    assert saved["player_status_claims_created"] == 0
    assert saved["evidence_ledger_modified"] is False
    assert saved["betting_status"] == "NO_BET"


def test_past_game_is_not_returned_as_upcoming(tmp_path):
    report, rows, _ = _run(
        tmp_path, [_mention()],
        [_game(event_start_utc="2026-11-23T17:00:00Z")],
    )
    assert rows[0]["schedule_context_status"] == "NO_UPCOMING_TEAM_GAME_IN_SCHEDULE"
    assert rows[0]["candidate_team_game_count"] == "0"
    assert rows[0]["candidate_team_game_ids"] == ""


def test_other_team_game_does_not_create_team_context(tmp_path):
    _, rows, _ = _run(
        tmp_path, [_mention()],
        [_game(home_team_abbrev="TOR", away_team_abbrev="MTL")],
    )
    assert rows[0]["schedule_context_status"] == "NO_UPCOMING_TEAM_GAME_IN_SCHEDULE"


def test_ambiguous_identity_can_only_create_team_level_hint(tmp_path):
    mention = _mention(identity_match_status="AMBIGUOUS_CURRENT_ROSTER_MATCH")
    _, rows, saved = _run(tmp_path, [mention], [_game()])
    assert rows[0]["schedule_context_status"] == "TEAM_HAS_UPCOMING_SCHEDULED_GAME"
    assert rows[0]["identity_match_status"] == "AMBIGUOUS_CURRENT_ROSTER_MATCH"
    assert saved["specific_game_assignments"] == 0


def test_rejects_schedule_observed_after_article_capture(tmp_path):
    with pytest.raises(ValueError, match="must not occur after"):
        _run(
            tmp_path, [_mention()],
            [_game(observed_at_utc="2026-11-23T18:01:00Z")],
        )


def test_rejects_reviewed_or_promoted_mentions(tmp_path):
    with pytest.raises(ValueError, match="UNREVIEWED"):
        _run(tmp_path, [_mention(review_status="REVIEWED")], [_game()])
