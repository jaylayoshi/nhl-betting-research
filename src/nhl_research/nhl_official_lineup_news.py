"""Discover official NHL.com lineup and availability news articles.

This is a source-discovery queue only. Headlines and article links are not
player-level evidence and never promote participation or starting-goalie status.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

INDEX_URL = "https://www.nhl.com/news/"
KEYWORDS = re.compile(
    r"lineup|starting goalie|projected|nhl status report|status report:|"
    r"injury status|\\bout\\b|\\bto miss\\b|\\bwill miss\\b|return to lineup",
    re.IGNORECASE,
)
EXCLUDED_TITLE_TERMS = re.compile(r"fantasy|podcast|rankings|\\bstats\\b|celebrity|guest feature", re.IGNORECASE)

FIELDS = (
    "captured_at_utc", "published_date_text", "article_title", "article_url",
    "source_publisher", "source_type", "source_team_slug", "discovery_reason", "source_record_id",
    "review_status", "player_identity_status", "participation_status",
)
TEAM_NEWS_SLUGS = {
    "anaheim-ducks", "boston-bruins", "buffalo-sabres", "calgary-flames",
    "carolina-hurricanes", "chicago-blackhawks", "colorado-avalanche",
    "columbus-blue-jackets", "dallas-stars", "detroit-red-wings",
    "edmonton-oilers", "florida-panthers", "los-angeles-kings",
    "minnesota-wild", "montreal-canadiens", "nashville-predators",
    "new-jersey-devils", "new-york-islanders", "new-york-rangers",
    "ottawa-senators", "philadelphia-flyers", "pittsburgh-penguins",
    "san-jose-sharks", "seattle-kraken", "st-louis-blues",
    "tampa-bay-lightning", "toronto-maple-leafs", "utah-mammoth",
    "vancouver-canucks", "vegas-golden-knights", "washington-capitals",
    "winnipeg-jets",
}

def _source_team_slug(path: str) -> str:
    parts = [part for part in path.split("/") if part]
    if len(parts) >= 3 and parts[0] in TEAM_NEWS_SLUGS and parts[1] == "news":
        return parts[0]
    return ""

class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._parts = []

    def handle_data(self, data):
        if self._href is not None:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join(" ".join(self._parts).split())))
            self._href = None
            self._parts = []

def _official_nhl_url(url: str) -> bool:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (host == "nhl.com" or host.endswith(".nhl.com"))

def discover_articles(html_text: str, captured_at_utc: str, *, index_url: str = INDEX_URL) -> list[dict[str, str]]:
    if not _official_nhl_url(index_url):
        raise ValueError("Index URL must be an HTTPS NHL.com URL.")
    captured = datetime.fromisoformat(captured_at_utc.replace("Z", "+00:00"))
    if captured.tzinfo is None or captured.utcoffset() is None or captured.utcoffset().total_seconds() != 0:
        raise ValueError("captured_at_utc must explicitly use UTC.")
    parser = _Links()
    parser.feed(html_text)
    output = []
    seen = set()
    for href, title in parser.links:
        if not title or not KEYWORDS.search(title) or EXCLUDED_TITLE_TERMS.search(title):
            continue
        url = urljoin(index_url, href)
        if not _official_nhl_url(url):
            continue
        parsed = urlsplit(url)
        central_news_path = parsed.path.startswith("/news/") and parsed.path.rstrip("/") != "/news"
        team_slug = _source_team_slug(parsed.path)
        if not (central_news_path or team_slug):
            continue
        url = parsed._replace(query="", fragment="").geturl()
        if url in seen:
            continue
        seen.add(url)
        digest = hashlib.sha256(f"{captured_at_utc}|{url}|{title}".encode()).hexdigest()
        output.append({
            "captured_at_utc": captured_at_utc,
            "published_date_text": "",
            "article_title": title[:300],
            "article_url": url,
            "source_publisher": "NHL.com",
            "source_type": "OFFICIAL_NHL_TEAM_ARTICLE_DISCOVERY" if team_slug else "OFFICIAL_NHL_ARTICLE_DISCOVERY",
            "source_team_slug": team_slug,
            "discovery_reason": "TITLE_KEYWORD_MATCH",
            "source_record_id": digest,
            "review_status": "UNREVIEWED",
            "player_identity_status": "NOT_ASSESSED",
            "participation_status": "NOT_ESTABLISHED",
        })
    output.sort(key=lambda row: (row["article_url"], row["article_title"]))
    return output

def capture_news(output_csv: str | Path, report_json: str | Path, *, html_text: str | None = None,
                 captured_at_utc: str | None = None, session: requests.Session | None = None) -> dict:
    captured = captured_at_utc or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    if html_text is None:
        client = session or requests.Session()
        response = client.get(INDEX_URL, timeout=25,
            headers={"User-Agent": "nhl-betting-research/0.1 (+research)"})
        response.raise_for_status()
        if "text/html" not in response.headers.get("Content-Type", "").casefold():
            raise ValueError("NHL.com news index did not return HTML.")
        if not _official_nhl_url(response.url):
            raise ValueError("NHL.com news index redirected outside NHL.com.")
        html_text = response.text
    rows = discover_articles(html_text, captured)
    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    report = {
        "source_url": INDEX_URL, "captured_at_utc": captured,
        "discovered_article_rows": len(rows),
        "unique_article_urls": len({r["article_url"] for r in rows}),
        "all_rows_unreviewed": True,
        "confirmed_player_rows": 0,
        "permanent_ledger_modified": False,
        "status": "ARTICLES_DISCOVERED" if rows else "NO_MATCHING_ARTICLES",
        "betting_status": "NO_BET",
        "limitations": [
            "Discovery uses official NHL.com news-index anchor titles only; article bodies are not interpreted.",
            "Team attribution is populated only for an exact allowlisted /team-slug/news/ URL path; central NHL news remains unattributed.",
            "A keyword match is not proof of a player-level claim, participation, scratch, injury, or goalie start.",
            "All rows remain UNREVIEWED and NOT_ESTABLISHED; no player IDs are assigned.",
            "No permanent evidence ledger or betting eligibility state is modified.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report

def main() -> int:
    parser = argparse.ArgumentParser(description="Discover official NHL.com lineup and availability news.")
    parser.add_argument("--output", default="data/processed/nhl_official_lineup_news.csv")
    parser.add_argument("--report", default="data/processed/nhl_official_lineup_news_report.json")
    args = parser.parse_args()
    report = capture_news(args.output, args.report)
    for key in ("discovered_article_rows", "unique_article_urls", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("All discovered articles remain unreviewed; no participation claims were generated.")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
