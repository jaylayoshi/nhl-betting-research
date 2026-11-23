"""Capture official NHL.com article body blocks for human review only.

No player claims, identities, participation statuses, or betting eligibility are
inferred here. Each extracted heading/paragraph remains unreviewed source text.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import requests

FIELDS = (
    "captured_at_utc", "article_url", "article_title", "source_publisher",
    "published_at_utc", "publication_metadata_source", "publication_time_status",
    "block_type", "section_heading", "block_index", "body_text",
    "source_record_id", "review_status",
)


def _official_url(url: str) -> bool:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (host == "nhl.com" or host.endswith(".nhl.com"))


class _ArticleBlocks(HTMLParser):
    """Extract article text while excluding obvious site chrome and non-content."""

    BLOCK_TAGS = {"h1", "h2", "h3", "p", "li"}
    EXCLUDED_TAGS = {"nav", "footer", "aside", "script", "style", "noscript", "svg"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self.active: dict | None = None
        self.suppressed_depth = 0

    def handle_starttag(self, tag, attrs):
        if self.suppressed_depth:
            self.suppressed_depth += 1
            return
        if tag in self.EXCLUDED_TAGS:
            self.suppressed_depth = 1
            self.active = None
            return
        if tag in self.BLOCK_TAGS and self.active is None:
            self.active = {"tag": tag, "parts": []}

    def handle_startendtag(self, tag, attrs):
        # Self-closing elements cannot contribute article text.
        return

    def handle_data(self, data):
        if self.suppressed_depth == 0 and self.active is not None:
            self.active["parts"].append(data)

    def handle_endtag(self, tag):
        if self.suppressed_depth:
            self.suppressed_depth -= 1
            return
        if self.active is not None and tag == self.active["tag"]:
            value = " ".join(" ".join(self.active["parts"]).split())
            if value:
                self.blocks.append((tag, value))
            self.active = None


def extract_article_blocks(html_text: str) -> list[tuple[str, str]]:
    parser = _ArticleBlocks()
    parser.feed(html_text)
    return parser.blocks


def capture_articles(news_csv: str | Path, output_csv: str | Path, report_json: str | Path,
                     *, captured_at_utc: str | None = None,
                     session: requests.Session | None = None) -> dict:
    captured = captured_at_utc or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    parsed_time = datetime.fromisoformat(captured.replace("Z", "+00:00"))
    if parsed_time.tzinfo is None or parsed_time.utcoffset() is None or parsed_time.utcoffset().total_seconds() != 0:
        raise ValueError("captured_at_utc must explicitly use UTC.")

    client = session or requests.Session()
    rows: list[dict[str, str]] = []
    failures: list[dict[str, str]] = []
    with Path(news_csv).open(newline="", encoding="utf-8") as handle:
        articles = list(csv.DictReader(handle))

    for article in articles:
        url = article.get("article_url", "").strip()
        title = article.get("article_title", "").strip()
        if not _official_url(url):
            failures.append({"article_url": url, "reason": "NON_OFFICIAL_ARTICLE_URL"})
            continue
        try:
            response = client.get(url, timeout=25, headers={"User-Agent": "nhl-betting-research/0.1 (+research)"})
            response.raise_for_status()
            if "text/html" not in response.headers.get("Content-Type", "").casefold():
                raise ValueError("ARTICLE_RESPONSE_NOT_HTML")
            if not _official_url(response.url):
                raise ValueError("ARTICLE_REDIRECTED_OUTSIDE_NHL")
            blocks = extract_article_blocks(response.text)
            heading = ""
            block_index = 0
            for tag, body in blocks:
                if tag in {"h1", "h2", "h3"}:
                    heading = body
                if tag not in {"p", "li"}:
                    continue
                block_index += 1
                digest = hashlib.sha256(
                    f"{captured}|{url}|{tag}|{block_index}|{body}".encode("utf-8")
                ).hexdigest()
                rows.append({
                    "captured_at_utc": captured,
                    "article_url": url,
                    "article_title": title,
                    "source_publisher": "NHL.com",
                    "block_type": "PARAGRAPH" if tag == "p" else "LIST_ITEM",
                    "section_heading": heading,
                    "block_index": str(block_index),
                    "body_text": body,
                    "source_record_id": digest,
                    "review_status": "UNREVIEWED",
                })
        except (requests.RequestException, ValueError) as exc:
            failures.append({"article_url": url, "reason": str(exc)[:300]})

    out = Path(output_csv)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    report = {
        "captured_at_utc": captured,
        "input_article_rows": len(articles),
        "captured_article_blocks": len(rows),\n        "articles_with_verified_publication_time": len({r["article_url"] for r in rows if r["publication_time_status"] == "VERIFIED_OFFICIAL_PAGE_METADATA"}),\n        "articles_with_unknown_or_invalid_publication_time": len({r["article_url"] for r in rows if r["publication_time_status"] != "VERIFIED_OFFICIAL_PAGE_METADATA"}),
        "articles_with_captured_blocks": len({r["article_url"] for r in rows}),
        "article_fetch_failures": len(failures),
        "failures": failures,
        "all_blocks_unreviewed": True,
        "player_claims_generated": 0,
        "player_ids_assigned": 0,
        "permanent_ledger_modified": False,
        "betting_status": "NO_BET",
        "status": "ARTICLE_BLOCKS_CAPTURED" if rows else "NO_ARTICLE_BLOCKS_CAPTURED",
        "limitations": [
            "Visible headings, paragraphs, and list items are captured outside obvious navigation, footer, sidebar, script, style, and SVG regions.",
            "HTML structure can change; this filter is a noise reduction step, not proof every retained block is article body text.",
            "Captured article text is unreviewed source material, not a verified player, team, game, injury, scratch, participation, or goalie-start claim.",\n            "Publication timestamps are accepted only from explicit official-page metadata; capture time, URL, title, and schedule time are never used as substitutes.",\n            "Missing or invalid publication metadata remains PUBLICATION_TIME_UNKNOWN or PUBLICATION_TIME_INVALID; timestamps do not establish claim validity or player status.",
            "No player identity resolution, schedule matching, evidence promotion, or betting eligibility changes occur.",
            "A failed article fetch is retained in the report and does not invalidate other captured articles.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture official NHL.com lineup article text for review.")
    parser.add_argument("--input", default="data/processed/nhl_official_lineup_news.csv")
    parser.add_argument("--output", default="data/processed/nhl_official_lineup_article_blocks.csv")
    parser.add_argument("--report", default="data/processed/nhl_official_lineup_article_blocks_report.json")
    args = parser.parse_args()
    report = capture_articles(args.input, args.output, args.report)
    for key in ("input_article_rows", "captured_article_blocks", "articles_with_captured_blocks",
                "article_fetch_failures", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("All captured article blocks remain UNREVIEWED; no player claims were generated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
