"""Fail-closed mapping of PropLine events to canonical NHL schedule games.

Provider event IDs are retained as provider identifiers and never treated as
NHL game IDs. Matching requires exact home/away team identity and UTC start.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

TEAM_NAME_TO_ABBREV = {
    "anaheim ducks": "ANA",
    "boston bruins": "BOS",
    "buffalo sabres": "BUF",
    "calgary flames": "CGY",
    "carolina hurricanes": "CAR",
    "chicago blackhawks": "CHI",
    "colorado avalanche": "COL",
    "columbus blue jackets": "CBJ",
    "dallas stars": "DAL",
    "detroit red wings": "DET",
    "edmonton oilers": "EDM",
    "florida panthers": "FLA",
    "los angeles kings": "LAK",
    "minnesota wild": "MIN",
    "montreal canadiens": "MTL",
    "nashville predators": "NSH",
    "new jersey devils": "NJD",
    "new york islanders": "NYI",
    "new york rangers": "NYR",
    "ottawa senators": "OTT",
    "philadelphia flyers": "PHI",
    "pittsburgh penguins": "PIT",
    "san jose sharks": "SJS",
    "seattle kraken": "SEA",
    "st. louis blues": "STL",
    "tampa bay lightning": "TBL",
    "toronto maple leafs": "TOR",
    "utah mammoth": "UTA",
    "utah hockey club": "UTA",
    "vancouver canucks": "VAN",
    "vegas golden knights": "VGK",
    "washington capitals": "WSH",
    "winnipeg jets": "WPG",
}


def _utc(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty ISO-8601 timestamp.")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include an explicit timezone.")
    if parsed.utcoffset().total_seconds() != 0:
        raise ValueError(f"{field} must be expressed in UTC.")
    return parsed.astimezone(timezone.utc)


def _team_abbrev(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty team name.")
    key = " ".join(value.casefold().split())
    if key not in TEAM_NAME_TO_ABBREV:
        raise ValueError(f"Unrecognized PropLine team name: {value!r}.")
    return TEAM_NAME_TO_ABBREV[key]


def reconcile_event(event: dict[str, Any],
                    schedule_rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Return canonical NHL game identity only for one exact schedule match."""
    if not isinstance(event, dict):
        raise ValueError("PropLine event must be an object.")
    provider_event_id = event.get("id")
    if provider_event_id in (None, ""):
        raise ValueError("PropLine event is missing provider event ID.")
    home = _team_abbrev(event.get("home_team"), "home_team")
    away = _team_abbrev(event.get("away_team"), "away_team")
    if home == away:
        raise ValueError("PropLine event has identical home and away teams.")
    start = _utc(event.get("commence_time"), "commence_time")

    matches = []
    for row in schedule_rows:
        if (str(row.get("home_team_abbrev", "")).strip().upper() == home
                and str(row.get("away_team_abbrev", "")).strip().upper() == away
                and _utc(row.get("event_start_utc"), "schedule event_start_utc") == start):
            matches.append(row)
    if len(matches) != 1:
        raise ValueError(
            f"Expected exactly one NHL schedule match for provider event "
            f"{provider_event_id}; found {len(matches)}."
        )
    match = matches[0]
    game_id = str(match.get("game_id", "")).strip()
    if not game_id:
        raise ValueError("Matched NHL schedule row is missing game_id.")
    return {
        "provider_event_id": str(provider_event_id),
        "game_id": game_id,
        "game_date": str(match.get("game_date", "")),
        "event_start_utc": start.isoformat().replace("+00:00", "Z"),
        "home_team_abbrev": home,
        "away_team_abbrev": away,
        "match_method": "exact_home_away_utc_start",
        "match_status": "MATCHED",
    }


def reconcile_events(events: Iterable[dict[str, Any]],
                     schedule_rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reconcile a batch; duplicate provider IDs or NHL game mappings fail closed."""
    schedule = list(schedule_rows)
    results = [reconcile_event(event, schedule) for event in events]
    provider_ids = [row["provider_event_id"] for row in results]
    game_ids = [row["game_id"] for row in results]
    if len(provider_ids) != len(set(provider_ids)):
        raise ValueError("Duplicate PropLine provider event IDs in response.")
    if len(game_ids) != len(set(game_ids)):
        raise ValueError("Multiple PropLine events map to the same NHL game.")
    return results
