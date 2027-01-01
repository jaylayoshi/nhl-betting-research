"""Capture official NHL.com projected lineups as EXPECTED-only research observations.

This source is editorial projection, not final game roster or proof of participation.
The output is staging-only and is never merged into the permanent evidence ledger.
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
from typing import Any

import requests

SOURCE_URL = "https://www.nhl.com/news/nhl-lineup-projections-2026-27-season"
TEAM_ALIASES = {
    "ducks": "ANA", "bruins": "BOS", "sabres": "BUF", "flames": "CGY",
    "hurricanes": "CAR", "blackhawks": "CHI", "avalanche": "COL",
    "blue jackets": "CBJ", "stars": "DAL", "red wings": "DET",
    "oilers": "EDM", "panthers": "FLA", "kings": "LAK", "wild": "MIN",
    "canadiens": "MTL", "predators": "NSH", "devils": "NJD",
    "islanders": "NYI", "rangers": "NYR", "senators": "OTT",
    "flyers": "PHI", "penguins": "PIT", "sharks": "SJS", "kraken": "SEA",
    "blues": "STL", "lightning": "TBL", "maple leafs": "TOR",
    "mammoth": "UTA", "canucks": "VAN", "golden knights": "VGK",
    "capitals": "WSH", "jets": "WPG",
}
FIELDS = (
    "captured_at_utc", "article_published_date", "event_start_utc",
    "game_date", "game_id", "team_abbrev", "opponent_abbrev",
    "player_id", "player_name", "position_group", "participation_status",
    "source_evidence_type", "source_publisher", "source_url",
    "source_record_id", "source_excerpt", "identity_resolution_status",
)


class _VisibleText(HTMLParser):
    BLOCKS = {"p", "div", "h1", "h2", "h3", "h4", "li", "br"}
    SKIP = {"script", "style", "noscript", "svg", "nav", "header", "footer"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.skip_stack:
            if tag in self.SKIP:
                self.skip_stack.append(tag)
            return
        if tag in self.SKIP:
            self.skip_stack.append(tag)
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.skip_stack:
            if tag == self.skip_stack[-1]:
                self.skip_stack.pop()
            return
        if tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip_stack:
            self.parts.append(data)

    def lines(self) -> list[str]:
        raw = "".join(self.parts)
        return [re.sub(r"\s+", " ", part).strip() for part in raw.splitlines()
                if re.sub(r"\s+", " ", part).strip()]


def _team(value: str) -> str | None:
    return TEAM_ALIASES.get(value.strip().casefold())


def _read_schedule(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        required = {"event_start_utc", "game_date", "game_id", "game_state",
                    "schedule_state", "home_team_abbrev", "away_team_abbrev"}
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError("Schedule is missing fields: " + ", ".join(missing))
        return [{k: (v or "").strip() for k, v in row.items()} for row in reader]


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError("Schedule event_start_utc must explicitly use UTC.")
    return parsed.astimezone(timezone.utc)


def _fetch_article(session: requests.Session | None = None) -> tuple[str, str]:
    client = session or requests.Session()
    response = client.get(
        SOURCE_URL, timeout=25,
        headers={"User-Agent": "nhl-betting-research/0.1 (+research)"},
    )
    response.raise_for_status()
    if "text/html" not in response.headers.get("Content-Type", "").casefold():
        raise ValueError("NHL.com lineup source did not return HTML.")
    if "nhl.com" not in (requests.utils.urlparse(response.url).hostname or "").casefold():
        raise ValueError("Lineup source redirected away from NHL.com.")
    return response.text, datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def capture_projected_lineups(
    schedule_csv: str | Path,
    output_csv: str | Path,
    report_json: str | Path,
    *,
    html_text: str | None = None,
    captured_at_utc: str | None = None,
) -> dict[str, Any]:
    schedule = _read_schedule(schedule_csv)
    if html_text is None:
        html_text, fetched_at = _fetch_article()
        captured = captured_at_utc or fetched_at
    else:
        captured = captured_at_utc or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    captured_dt = datetime.fromisoformat(captured.replace("Z", "+00:00"))
    if captured_dt.tzinfo is None or captured_dt.utcoffset() is None or captured_dt.utcoffset().total_seconds() != 0:
        raise ValueError("captured_at_utc must explicitly use UTC.")

    parser = _VisibleText()
    parser.feed(html_text)
    lines = parser.lines()
    published_date = ""
    for line in lines:
        match = re.search(r"\b(January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, \d{4}\b", line)
        if match:
            published_date = match.group(0)
            break

    future_games = []
    for row in schedule:
        if row["game_state"].upper() != "FUT" or row["schedule_state"].upper() != "OK":
            continue
        if _utc(row["event_start_utc"]) > captured_dt.astimezone(timezone.utc):
            future_games.append(row)

    # Never attach editorial projection text to a different game date, including rematches.
    source_date = datetime.strptime(published_date, "%B %d, %Y").date() if published_date else None
    date_matched_games = [
        game for game in future_games
        if source_date is not None and game["game_date"] == source_date.isoformat()
    ]
    source_date_schedule_games = [
        game for game in schedule
        if source_date is not None and game["game_date"] == source_date.isoformat()
    ]
    source_date_matches_schedule = bool(date_matched_games)

    matchup_re = re.compile(r"^(.+?)\s+\([^)]+\)\s+at\s+(.+?)\s+\([^)]+\)$", re.I)
    lineup_re = re.compile(r"^(.+?)\s+projected lineup$", re.I)
    current_pair: tuple[str, str] | None = None
    current_team: str | None = None
    team_lines: list[tuple[tuple[str, str], str, str]] = []
    unmatched_matchups: list[str] = []
    for line in lines:
        matchup = matchup_re.match(line)
        if matchup:
            first, second = _team(matchup.group(1)), _team(matchup.group(2))
            current_pair = (first, second) if first and second else None
            current_team = None
            if current_pair is None:
                unmatched_matchups.append(line)
            continue
        lineup = lineup_re.match(line)
        if lineup:
            current_team = _team(lineup.group(1))
            continue
        if line.casefold().startswith(("scratched:", "injured:", "status report")):
            current_team = None
            continue
        if current_pair and current_team and current_team in current_pair:
            team_lines.append((current_pair, current_team, line))

    matched_games: dict[tuple[str, str], dict[str, str]] = {}
    unmatched_pairs: list[str] = []
    for pair in {entry[0] for entry in team_lines}:
        matches = [g for g in date_matched_games if
                   {g["home_team_abbrev"], g["away_team_abbrev"]} == set(pair)]
        if len(matches) == 1:
            matched_games[pair] = matches[0]
        else:
            unmatched_pairs.append("/".join(sorted(pair)))

    output: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for pair, team, source_line in team_lines:
        game = matched_games.get(pair)
        if not game:
            continue
        opponent = game["away_team_abbrev"] if team == game["home_team_abbrev"] else game["home_team_abbrev"]
        names = [part.strip(" .") for part in re.split(r"\s+(?:--|–|—)\s+", source_line) if part.strip(" .")]
        for name in names:
            if len(name) < 3 or ":" in name or name.casefold() in {"none"}:
                continue
            key = (game["game_id"], team, name.casefold())
            if key in seen:
                continue
            seen.add(key)
            record = hashlib.sha256(
                f"{SOURCE_URL}|{captured}|{game['game_id']}|{team}|{name}".encode("utf-8")
            ).hexdigest()
            output.append({
                "captured_at_utc": captured, "article_published_date": published_date,
                "event_start_utc": game["event_start_utc"], "game_date": game["game_date"],
                "game_id": game["game_id"], "team_abbrev": team, "opponent_abbrev": opponent,
                "player_id": "", "player_name": name, "position_group": "UNRESOLVED",
                "participation_status": "EXPECTED",
                "source_evidence_type": "OFFICIAL_PROJECTED_LINEUP",
                "source_publisher": "NHL.com", "source_url": SOURCE_URL,
                "source_record_id": record, "source_excerpt": source_line[:500],
                "identity_resolution_status": "PLAYER_ID_NOT_RESOLVED",
            })

    output.sort(key=lambda r: (r["event_start_utc"], r["game_id"], r["team_abbrev"], r["player_name"]))
    target = Path(output_csv)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(output)

    report = {
        "source_url": SOURCE_URL, "source_publisher": "NHL.com",
        "article_published_date": published_date, "captured_at_utc": captured,
        "future_schedule_games_considered": len(future_games),
        "source_date_matches_schedule": source_date_matches_schedule,
        "date_matched_future_games": len(date_matched_games),
        "source_date_schedule_games": len(source_date_schedule_games),
        "team_lineup_text_rows": len(team_lines),
        "matched_games": len(matched_games),
        "unmatched_matchups": sorted(set(unmatched_matchups + unmatched_pairs)),
        "projected_player_rows": len(output),
        "unique_game_player_team_keys": len(seen),
        "confirmed_rows": 0, "permanent_ledger_modified": False,
        "status": ("CAPTURED" if output else
                   "NO_FUTURE_GAMES_ON_SOURCE_DATE" if source_date_schedule_games and not date_matched_games else
                   "STALE_SOURCE_DATE" if team_lines and future_games and not source_date_matches_schedule else
                   "NO_MATCHED_PROJECTED_PLAYERS" if team_lines else "NO_PROJECTIONS_PARSED"),
        "betting_status": "NO_BET",
        "limitations": [
            "NHL.com labels this article as projected lineups; every parsed player remains EXPECTED.",
            "Projected lineup text does not prove a player will dress, participate, or start in goal.",
            "Player IDs and position groups are intentionally unresolved; no name-only identity match is performed.",
            "Scratched/injured text is not converted into confirmed OUT or scratched evidence.",
            "This output is staging-only and is never appended to the permanent player evidence ledger.",
            "The NHL.com article is editorial content and its format may change; unparsed or unmatched sections remain visible.",
            "Article publication date must match the scheduled game date; stale or undated projections are never matched to future rematches.",
        ],
    }
    Path(report_json).parent.mkdir(parents=True, exist_ok=True)
    Path(report_json).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture official NHL.com projected lineups as EXPECTED-only observations.")
    parser.add_argument("--schedule", required=True)
    parser.add_argument("--output", default="data/processed/nhl_projected_lineup_candidates.csv")
    parser.add_argument("--report", default="data/processed/nhl_projected_lineup_report.json")
    args = parser.parse_args()
    report = capture_projected_lineups(args.schedule, args.output, args.report)
    print("NHL.com projected-lineup capture complete.")
    for key in ("article_published_date", "future_schedule_games_considered",
                "matched_games", "projected_player_rows", "status", "betting_status"):
        print(f"{key}: {report[key]}")
    print("All projected players remain EXPECTED; no confirmation or ledger promotion occurs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
