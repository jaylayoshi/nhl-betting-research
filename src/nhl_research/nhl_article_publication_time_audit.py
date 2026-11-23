"""Audit official NHL article publication-time metadata; review-only, never a status claim."""
from __future__ import annotations
import argparse, csv, json
from datetime import datetime, timezone
from pathlib import Path

INPUT_FIELDS = {"captured_at_utc", "article_url", "article_title", "published_at_utc",
                "publication_metadata_source", "publication_time_status"}
OUTPUT_FIELDS = ("article_url", "article_title", "captured_at_utc", "published_at_utc",
                 "publication_metadata_source", "publication_time_status",
                 "publication_age_minutes", "publication_age_bucket",
                 "review_status", "claim_currentness_status")

def _time(value: str):
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)

def audit_publication_times(input_csv, output_csv, report_json):
    with Path(input_csv).open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = INPUT_FIELDS - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Article blocks missing required fields: {', '.join(sorted(missing))}")
        rows = list(reader)
    articles = {}
    for row in rows:
        key = row["article_url"]
        identity = (row["article_title"], row["captured_at_utc"], row["published_at_utc"],
                    row["publication_metadata_source"], row["publication_time_status"])
        if key in articles and articles[key] != identity:
            raise ValueError(f"Inconsistent publication metadata across blocks for {key}")
        articles[key] = identity
    output = []
    for url, (title, captured_raw, published_raw, source, status) in sorted(articles.items()):
        captured = _time(captured_raw)
        published = _time(published_raw)
        age, bucket, claim_status = "", "PUBLICATION_TIME_UNKNOWN", "NOT_ASSESSED"
        if status == "PUBLICATION_TIME_INVALID" or (published_raw and published is None):
            bucket, claim_status = "PUBLICATION_TIME_INVALID", "NOT_ASSESSED"
        elif status == "VERIFIED_OFFICIAL_PAGE_METADATA" and published and captured:
            delta = (captured - published).total_seconds() / 60
            if delta < 0:
                bucket, claim_status = "PUBLICATION_TIMESTAMP_AFTER_CAPTURE_INVALID", "NOT_ASSESSED"
            else:
                age = str(round(delta, 2))
                if delta < 24 * 60:
                    bucket = "AGE_UNDER_24_HOURS"
                elif delta < 7 * 24 * 60:
                    bucket = "AGE_1_TO_7_DAYS"
                else:
                    bucket = "AGE_OVER_7_DAYS"
        output.append({
            "article_url": url, "article_title": title, "captured_at_utc": captured_raw,
            "published_at_utc": published_raw, "publication_metadata_source": source,
            "publication_time_status": status, "publication_age_minutes": age,
            "publication_age_bucket": bucket, "review_status": "UNREVIEWED",
            "claim_currentness_status": claim_status,
        })
    target = Path(output_csv); target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_FIELDS); writer.writeheader(); writer.writerows(output)
    counts = {}
    for row in output:
        counts[row["publication_age_bucket"]] = counts.get(row["publication_age_bucket"], 0) + 1
    report = {
        "article_rows": len(output), "publication_age_bucket_counts": dict(sorted(counts.items())),
        "all_rows_unreviewed": True, "claim_currentness_established": False,
        "player_status_claims_created": 0, "game_identity_claims_created": 0,
        "participation_claims_created": 0, "evidence_ledger_modified": False,
        "betting_status": "NO_BET", "status": "ARTICLE_PUBLICATION_TIME_AUDIT_COMPLETE",
        "limitations": [
            "Age buckets describe time between verified official-page publication metadata and article capture only.",
            "An article's age does not establish whether a quoted injury, scratch, lineup, or availability claim remains current.",
            "No game is assigned; no player availability, injury, scratch, dressing, participation, or goalie start is inferred.",
            "Capture time, URL, title, and schedule observation time are never treated as publication timestamps.",
            "Unknown, invalid, and future timestamps remain explicitly unverified; all rows are review-only.",
        ],
    }
    Path(report_json).parent.mkdir(parents=True, exist_ok=True)
    Path(report_json).write_text(json.dumps(report, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
    return report

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", default="data/processed/nhl_official_lineup_article_blocks.csv")
    p.add_argument("--output", default="data/processed/nhl_article_publication_time_audit.csv")
    p.add_argument("--report", default="data/processed/nhl_article_publication_time_audit_report.json")
    a = p.parse_args()
    r = audit_publication_times(a.input, a.output, a.report)
    for k in ("article_rows", "publication_age_bucket_counts", "status", "betting_status"): print(f"{k}: {r[k]}")
    return 0
if __name__ == "__main__": raise SystemExit(main())
