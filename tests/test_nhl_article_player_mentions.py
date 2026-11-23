import csv
import json

from nhl_research.nhl_article_player_mentions import build_article_player_mentions


def write(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_exact_full_name_mentions_are_staged_not_promoted(tmp_path):
    candidates = tmp_path / "candidates.csv"
    roster = tmp_path / "roster.csv"
    output = tmp_path / "mentions.csv"
    candidate_fields = ["captured_at_utc", "article_url", "article_title",
        "section_heading", "source_block_index", "source_record_id",
        "candidate_category", "trigger_phrase", "source_text"]
    roster_fields = ["player_id", "player_name", "team_abbrev", "position_code", "source_url"]
    write(candidates, candidate_fields, [{
        "captured_at_utc": "2026-11-22T20:00:00Z",
        "article_url": "https://www.nhl.com/news/example",
        "article_title": "Status report", "section_heading": "Team",
        "source_block_index": "1", "source_record_id": "block-1",
        "candidate_category": "INJURY_OR_UNAVAILABLE_TEXT",
        "trigger_phrase": "will not play",
        "source_text": "Nikolaj Ehlers will not play because of an injury.",
    }])
    write(roster, roster_fields, [
        {"player_id": "8478407", "player_name": "Nikolaj Ehlers",
         "team_abbrev": "CAR", "position_code": "L",
         "source_url": "https://api-web.nhle.com/v1/roster/CAR/current"},
    ])
    report_path = tmp_path / "report.json"
    report = build_article_player_mentions(candidates, roster, output, report_path)
    assert json.loads(report_path.read_text(encoding="utf-8"))["match_scope"] == "TRIGGER_SENTENCE_ONLY"
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert report["exact_identity_match_rows"] == 1
    assert rows[0]["matched_player_id"] == "8478407"
    assert rows[0]["matched_context"] == "Nikolaj Ehlers will not play because of an injury."
    assert report["match_scope"] == "TRIGGER_SENTENCE_ONLY"
    assert rows[0]["identity_match_status"] == "EXACT_NAME_MATCH"
    assert rows[0]["review_status"] == "UNREVIEWED"
    assert rows[0]["game_identity_status"] == "NOT_ESTABLISHED"
    assert rows[0]["participation_status"] == "NOT_ESTABLISHED"
    assert report["game_ids_assigned"] == 0
    assert report["participation_claims_created"] == 0
    assert report["evidence_ledger_modified"] is False
    assert report["betting_status"] == "NO_BET"



def test_names_outside_trigger_sentence_are_not_matched(tmp_path):
    candidates = tmp_path / "candidates.csv"
    roster = tmp_path / "roster.csv"
    output = tmp_path / "mentions.csv"
    candidate_fields = ["captured_at_utc", "article_url", "article_title",
        "section_heading", "source_block_index", "source_record_id",
        "candidate_category", "trigger_phrase", "source_text"]
    roster_fields = ["player_id", "player_name", "team_abbrev", "position_code", "source_url"]
    write(candidates, candidate_fields, [{
        "captured_at_utc": "2026-11-22T20:00:00Z",
        "article_url": "https://www.nhl.com/news/example",
        "article_title": "Status report", "section_heading": "Team",
        "source_block_index": "1", "source_record_id": "block-1",
        "candidate_category": "INJURY_OR_UNAVAILABLE_TEXT",
        "trigger_phrase": "will not play",
        "source_text": "Nikolaj Ehlers will not play because of an injury. Sebastian Aho scored twice.",
    }])
    write(roster, roster_fields, [
        {"player_id": "8478407", "player_name": "Nikolaj Ehlers",
         "team_abbrev": "CAR", "position_code": "L",
         "source_url": "https://api-web.nhle.com/v1/roster/CAR/current"},
        {"player_id": "8478427", "player_name": "Sebastian Aho",
         "team_abbrev": "CAR", "position_code": "C",
         "source_url": "https://api-web.nhle.com/v1/roster/CAR/current"},
    ])
    report = build_article_player_mentions(candidates, roster, output, tmp_path / "report.json")
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert report["player_mention_rows"] == 1
    assert rows[0]["matched_player_name"] == "Nikolaj Ehlers"
    assert rows[0]["matched_context"] == "Nikolaj Ehlers will not play because of an injury."


def test_ambiguous_same_name_across_rosters_is_not_collapsed(tmp_path):
    candidates = tmp_path / "candidates.csv"
    roster = tmp_path / "roster.csv"
    output = tmp_path / "mentions.csv"
    cf = ["captured_at_utc", "article_url", "article_title", "section_heading",
          "source_block_index", "source_record_id", "candidate_category",
          "trigger_phrase", "source_text"]
    rf = ["player_id", "player_name", "team_abbrev", "position_code", "source_url"]
    write(candidates, cf, [{
        "captured_at_utc": "", "article_url": "https://www.nhl.com/news/example",
        "article_title": "", "section_heading": "", "source_block_index": "1",
        "source_record_id": "b", "candidate_category": "SCRATCH_LIST_TEXT",
        "trigger_phrase": "scratched", "source_text": "Alex Smith was scratched.",
    }])
    write(roster, rf, [
        {"player_id": "1", "player_name": "Alex Smith", "team_abbrev": "BOS",
         "position_code": "C", "source_url": "https://api-web.nhle.com/v1/roster/BOS/current"},
        {"player_id": "2", "player_name": "Alex Smith", "team_abbrev": "NYR",
         "position_code": "D", "source_url": "https://api-web.nhle.com/v1/roster/NYR/current"},
    ])
    report = build_article_player_mentions(candidates, roster, output, tmp_path / "report.json")
    with output.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert report["ambiguous_identity_match_rows"] == 2
    assert {r["matched_team_abbrev"] for r in rows} == {"BOS", "NYR"}
    assert all(r["identity_match_status"] == "AMBIGUOUS_CURRENT_ROSTER_MATCH" for r in rows)
    assert all(r["participation_status"] == "NOT_ESTABLISHED" for r in rows)


def test_partial_names_do_not_match(tmp_path):
    candidates = tmp_path / "candidates.csv"
    roster = tmp_path / "roster.csv"
    cf = ["captured_at_utc", "article_url", "article_title", "section_heading",
          "source_block_index", "source_record_id", "candidate_category",
          "trigger_phrase", "source_text"]
    rf = ["player_id", "player_name", "team_abbrev", "position_code", "source_url"]
    write(candidates, cf, [{
        "captured_at_utc": "", "article_url": "https://www.nhl.com/news/example",
        "article_title": "", "section_heading": "", "source_block_index": "1",
        "source_record_id": "b", "candidate_category": "INJURY_OR_UNAVAILABLE_TEXT",
        "trigger_phrase": "injured", "source_text": "Ehlers is injured.",
    }])
    write(roster, rf, [{
        "player_id": "8478407", "player_name": "Nikolaj Ehlers", "team_abbrev": "CAR",
        "position_code": "L", "source_url": "https://api-web.nhle.com/v1/roster/CAR/current",
    }])
    report = build_article_player_mentions(candidates, roster, tmp_path / "out.csv", tmp_path / "report.json")
    assert report["player_mention_rows"] == 0
