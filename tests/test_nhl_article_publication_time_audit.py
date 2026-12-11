import csv
import json
from pathlib import Path
import pytest
from nhl_research.nhl_official_lineup_article_capture import extract_article_metadata
from nhl_research.nhl_article_publication_time_audit import audit_publication_times

def test_extracts_explicit_official_article_published_time():
    html = '<meta property="article:published_time" content="2026-11-22T19:30:00Z"><p>Text</p>'
    assert extract_article_metadata(html) == (
        "2026-11-22T19:30:00Z", "article:published_time", "VERIFIED_OFFICIAL_PAGE_METADATA"
    )

def test_missing_and_invalid_publication_time_remain_unverified():
    assert extract_article_metadata("<h1>Nov 23, 2026</h1>") == ("", "", "PUBLICATION_TIME_UNKNOWN")
    assert extract_article_metadata('<meta property="article:published_time" content="yesterday">') == (
        "", "", "PUBLICATION_TIME_INVALID"
    )

@pytest.mark.parametrize("published,bucket,age", [
    ("2026-11-23T19:00:00Z", "AGE_UNDER_24_HOURS", True),
    ("2026-11-20T19:00:00Z", "AGE_1_TO_7_DAYS", True),
    ("2026-11-01T19:00:00Z", "AGE_OVER_7_DAYS", True),
    ("", "PUBLICATION_TIME_UNKNOWN", False),
    ("2026-11-24T19:00:00Z", "PUBLICATION_TIMESTAMP_AFTER_CAPTURE_INVALID", False),
])
def test_publication_age_buckets_never_use_capture_as_publication(tmp_path, published, bucket, age):
    source=tmp_path/"blocks.csv"
    fields=["captured_at_utc","article_url","article_title","published_at_utc","publication_metadata_source","publication_time_status"]
    with source.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        w.writerow({"captured_at_utc":"2026-11-23T20:00:00Z","article_url":"https://www.nhl.com/news/x",
          "article_title":"Nov 23, 2026 lineup", "published_at_utc":published,
          "publication_metadata_source":"article:published_time" if published else "",
          "publication_time_status":"VERIFIED_OFFICIAL_PAGE_METADATA" if published else "PUBLICATION_TIME_UNKNOWN"})
    report=audit_publication_times(source,tmp_path/"out.csv",tmp_path/"report.json")
    with (tmp_path/"out.csv").open(newline="",encoding="utf-8") as f: row=next(csv.DictReader(f))
    assert row["publication_age_bucket"]==bucket
    assert bool(row["publication_age_minutes"]) is age
    assert row["claim_currentness_status"]=="NOT_ASSESSED"
    assert report["claim_currentness_established"] is False
    assert report["evidence_ledger_modified"] is False
    assert report["betting_status"]=="NO_BET"
    assert json.loads((tmp_path/"report.json").read_text(encoding="utf-8")) == report
