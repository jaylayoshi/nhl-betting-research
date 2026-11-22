import csv
import json
import tempfile
import unittest

import requests
from pathlib import Path

from nhl_research.official_team_roster_capture import (
    _validate_roster_payload,
    capture_official_team_rosters,
)


class _Response:
    def __init__(self, payload, url):
        self._payload = payload
        self.url = url
        self.headers = {"Content-Type": "application/json"}
    def raise_for_status(self):
        return None
    def json(self):
        return self._payload


class _Session:
    def __init__(self, responses):
        self.responses = responses
        self.urls = []
    def get(self, url, **kwargs):
        self.urls.append(url)
        team = url.split("/roster/")[1].split("/")[0]
        return _Response(self.responses[team], url)


def _payload():
    return {
        "forwards": [
            {"id": 8478402, "firstName": {"default": "Connor"}, "lastName": {"default": "McDavid"}, "positionCode": "C"},
        ],
        "defensemen": [
            {"id": 8476459, "firstName": {"default": "Darnell"}, "lastName": {"default": "Nurse"}, "positionCode": "D"},
        ],
        "goalies": [
            {"id": 8479976, "firstName": {"default": "Stuart"}, "lastName": {"default": "Skinner"}, "positionCode": "G"},
        ],
    }


class OfficialTeamRosterCaptureTests(unittest.TestCase):
    def _schedule(self, path):
        fields = ["event_start_utc", "game_date", "game_id", "game_state",
                  "schedule_state", "home_team_abbrev", "away_team_abbrev"]
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerow({
                "event_start_utc": "2026-11-25T03:00:00Z", "game_date": "2026-11-24",
                "game_id": "2026020501", "game_state": "FUT", "schedule_state": "OK",
                "home_team_abbrev": "EDM", "away_team_abbrev": "VAN",
            })
            writer.writerow({
                "event_start_utc": "2026-11-20T03:00:00Z", "game_date": "2026-11-19",
                "game_id": "2026020401", "game_state": "FINAL", "schedule_state": "OK",
                "home_team_abbrev": "TOR", "away_team_abbrev": "MTL",
            })

    def test_current_team_rosters_are_scoped_to_future_game_identity_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            schedule = root / "schedule.csv"
            self._schedule(schedule)
            payload = _payload()
            session = _Session({"EDM": payload, "VAN": payload})
            report = capture_official_team_rosters(
                schedule, root / "rosters.csv", root / "report.json",
                captured_at_utc="2026-11-22T19:00:00Z", session=session,
            )
            self.assertEqual(report["future_games_considered"], 1)
            self.assertEqual(report["teams_requested"], 2)
            self.assertEqual(report["teams_with_roster_data"], 2)
            self.assertEqual(report["roster_player_rows"], 6)
            self.assertEqual(report["participation_confirmations"], 0)
            self.assertEqual(report["goalie_start_confirmations"], 0)
            self.assertFalse(report["permanent_ledger_modified"])
            with (root / "rosters.csv").open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual({r["game_id"] for r in rows}, {"2026020501"})
            self.assertEqual({r["team_abbrev"] for r in rows}, {"EDM", "VAN"})
            self.assertEqual({r["position_group"] for r in rows}, {"skaters", "goalies"})
            self.assertTrue(all(r["source_url"].startswith("https://api-web.nhle.com/v1/roster/") for r in rows))
            self.assertEqual(len({r["source_record_id"] for r in rows}), 6)

    def test_invalid_payload_shape_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "MISSING_EXPECTED_GROUPS"):
            _validate_roster_payload({"forwards": []}, "EDM")

    def test_invalid_player_identity_fails_closed(self):
        payload = {"forwards": [{"id": "123", "firstName": "A", "lastName": "B"}],
                   "defensemen": [], "goalies": []}
        with self.assertRaisesRegex(ValueError, "ID_OR_NAME_INVALID"):
            _validate_roster_payload(payload, "EDM")

    def test_roster_fetch_failure_is_reported_and_not_filled_by_guess(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            schedule = root / "schedule.csv"
            self._schedule(schedule)
            class FailingSession:
                def get(self, url, **kwargs):
                    raise requests.ConnectionError("network down")
            report = capture_official_team_rosters(
                schedule, root / "rosters.csv", root / "report.json",
                captured_at_utc="2026-11-22T19:00:00Z", session=FailingSession(),
            )
            self.assertEqual(report["teams_with_failures"], 2)
            self.assertEqual(report["roster_player_rows"], 0)
            self.assertEqual(report["status"], "NO_TEAM_ROSTERS_CAPTURED")


if __name__ == "__main__":
    unittest.main()
