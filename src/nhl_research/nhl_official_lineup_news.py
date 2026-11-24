"""Discover official NHL.com lineup and availability news articles.

This is a source-discovery queue only. Headlines and article links are not
player-level evidence and never promote participation or starting-goalie status.
"""
from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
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
    "ducks", "bruins", "sabres", "flames", "hurricanes", "blackhawks",
    "avalanche", "bluejackets", "stars", "redwings", "oilers", "panthers",
    "kings", "wild", "canadiens", "predators", "devils", "islanders",
    "rangers", "senators", "flyers", "penguins", "sharks", "kraken",
    "blues", "lightning", "mapleleafs", "mammoth", "canucks",
    "goldenknights", "capitals", "jets",
}
TEAM_INDEX_URLS = tuple(f"https://www.nhl.com/{slug}/news/" for slug in sorted(TEAM_NEWS_SLUGS))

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

def _fetch_html(url: str, *, timeout: int = 15) -> str:
    response = requests.get(url, timeout=timeout,
        headers={"User-Agent": "nhl-betting-research/0.1 (+research)"})
    response.raise_for_status()
    if "text/html" not in response.headers.get("Content-Type", "").casefold():
        raise ValueError("NHL.com index did not return HTML.")
    if not _official_nhl_url(response.url):
        raise ValueError("NHL.com index redirected outside NHL.com.")
    return response.text


def capture_news(output_csv: str | Path, report_json: str | Path, *, html_text: str | None = None,
                 captured_at_utc: str | None = None, session: requests.Session | None = None) -> dict:
    captured = captured_at_utc or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    rows: list[dict[str, str]] = []
    failed_team_indexes: list[dict[str, str]] = []
    successful_team_indexes = 0

    if html_text is None:
        client = session or requests.Session()
        response = client.get(INDEX_URL, timeout=25,
            headers={"User-Agent": "nhl-betting-research/0.1 (+research)"})
        response.raise_for_status()
        if "text/html" not in response.headers.get("Content-Type", "").casefold():
            raise ValueError("NHL.com news index did not return HTML.")
        if not _official_nhl_url(response.url):
            raise ValueError("NHL.com news index redirected outside NHL.com.")
        rows.extend(discover_articles(response.text, captured, index_url=INDEX_URL))

        # Visit each official team news index directly. A team-page failure is
        # reported but does not discard successful captures from other teams.
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(_fetch_html, url): url for url in TEAM_INDEX_URLS}
            for future in as_completed(futures):
                url = futures[future]
                slug = urlsplit(url).path.strip("/").split("/")[0]
                try:
                    team_html = future.result()
                    rows.extend(discover_articles(team_html, captured, index_url=url))
                    successful_team_indexes += 1
                except Exception as exc:
                    failed_team_indexes.append({"team_slug": slug, "url": url,
                                                "error": f"{type(exc).__name__}: {exc}"})
    else:
        rows.extend(discover_articles(html_text, captured))

    # Deduplicate article URLs across the central feed and all team indexes.
    deduplicated: dict[str, dict[str, str]] = {}
    for row in rows:
        url = row["article_url"]
        prior = deduplicated.get(url)
        if prior is None or (not prior["source_team_slug"] and row["source_team_slug"]):
            deduplicated[url] = row
    rows = sorted(deduplicated.values(), key=lambda row: (row["article_url"], row["article_title"]))

    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    report = {
        "source_url": INDEX_URL, "captured_at_utc": captured,
        "central_index_captured": html_text is not None or True,
        "team_indexes_attempted": len(TEAM_INDEX_URLS) if html_text is None else 0,
        "team_indexes_succeeded": successful_team_indexes,
        "team_indexes_failed": len(failed_team_indexes),
        "team_index_failures": sorted(failed_team_indexes, key=lambda item: item["team_slug"]),
        "discovered_article_rows": len(rows),
        "team_attributed_article_rows": sum(bool(row["source_team_slug"]) for row in rows),
        "unique_article_urls": len({r["article_url"] for r in rows}),
        "all_rows_unreviewed": True,
        "confirmed_player_rows": 0,
        "permanent_ledger_modified": False,
        "status": "ARTICLES_DISCOVERED" if rows else "NO_MATCHING_ARTICLES",
        "betting_status": "NO_BET",
        "limitations": [
            "Discovery visits the central NHL.com news index and each allowlisted official team /{team-slug}/news/ index.",
            "Team attribution is based on the exact allowlisted official team index path; central NHL news remains unattributed unless the same article is also found on a team index.",
            "A keyword match is not proof of a player-level claim, participation, scratch, injury, or goalie start.",
            "All rows remain UNREVIEWED and NOT_ESTABLISHED; no player IDs are assigned.",
            "Failed team indexes are reported individually; incomplete team coverage must not be interpreted as no team news.",
            "No permanent evidence ledger or betting eligibility state is modified.",
        ],
    }
    report_path = Path(report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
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
