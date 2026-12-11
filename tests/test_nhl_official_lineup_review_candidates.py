import csv
import json
import tempfile
import unittest
from pathlib import Path

from nhl_research.nhl_official_lineup_review_candidates import build_review_candidates


class OfficialLineupReviewCandidateTests(unittest.TestCase):
    def test_phrase_candidates_preserve_source_without_claim_extraction(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "blocks.csv"
            fields = ["captured_at_utc", "article_url", "article_title", "source_publisher",
                      "block_type", "section_heading", "block_index", "body_text",
                      "source_record_id", "review_status"]
            with source.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerow({
                    "captured_at_utc": "2026-11-22T18:00:00Z",
                    "article_url": "https://www.nhl.com/news/example",
                    "article_title": "Status Report",
                    "source_publisher": "NHL.com",
                    "block_type": "PARAGRAPH",
                    "section_heading": "Carolina Hurricanes",
                    "block_index": "4",
                    "body_text": "Nikolaj Ehlers will not play because of an injury.",
                    "source_record_id": "abc123",
                    "review_status": "UNREVIEWED",
                })
                writer.writerow({
                    "captured_at_utc": "2026-11-22T18:00:00Z",
                    "article_url": "https://www.nhl.com/news/example",
                    "article_title": "Status Report",
                    "source_publisher": "NHL.com",
                    "block_type": "PARAGRAPH",
                    "section_heading": "Goalies",
                    "block_index": "5",
                    "body_text": "The backup goalie could start tonight.",
                    "source_record_id": "def456",
                    "review_status": "UNREVIEWED",
                })
                writer.writerow({
                    "captured_at_utc": "2026-11-22T18:00:00Z",
                    "article_url": "https://www.nhl.com/news/example",
                    "article_title": "Status Report",
                    "source_publisher": "NHL.com",
                    "block_type": "PARAGRAPH",
                    "section_heading": "Other",
                    "block_index": "6",
                    "body_text": "Team practiced on Sunday.",
                    "source_record_id": "ghi789",
                    "review_status": "UNREVIEWED",
                })
            report = build_review_candidates(source, root / "review.csv", root / "report.json")
            self.assertEqual(report["source_blocks"], 3)
            self.assertEqual(json.loads((root / "report.json").read_text(encoding="utf-8")), report)
            self.assertEqual(report["review_candidate_rows"], 2)
            self.assertEqual(report["player_names_extracted"], 0)
            self.assertEqual(report["game_ids_assigned"], 0)
            self.assertFalse(report["permanent_ledger_modified"])
            with (root / "review.csv").open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["candidate_category"], "INJURY_OR_UNAVAILABLE_TEXT")
            self.assertEqual(rows[0]["source_text"], "Nikolaj Ehlers will not play because of an injury.")
            self.assertEqual(rows[0]["section_heading"], "Carolina Hurricanes")
            self.assertEqual(rows[0]["review_status"], "UNREVIEWED")
            self.assertEqual(rows[0]["player_identity_status"], "NOT_ASSESSED")
            self.assertEqual(rows[0]["participation_status"], "NOT_ESTABLISHED")
            self.assertEqual(rows[1]["candidate_category"], "POTENTIAL_STARTER_TEXT")

    def test_projected_scratch_and_explicit_start_language_are_distinct(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "blocks.csv"
            fields = ["body_text", "block_index", "source_record_id"]
            with source.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for i, text in enumerate([
                    "Projected lineup: Player A -- Player B",
                    "Scratched: Player C",
                    "The goalie will start for the home team.",
                ], start=1):
                    writer.writerow({"body_text": text, "block_index": str(i), "source_record_id": str(i)})
            build_review_candidates(source, root / "review.csv", root / "report.json")
            with (root / "review.csv").open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([r["candidate_category"] for r in rows], [
                "PROJECTED_LINEUP_TEXT", "SCRATCH_LIST_TEXT", "EXPLICIT_START_LANGUAGE"
            ])
            self.assertTrue(all(r["participation_status"] == "NOT_ESTABLISHED" for r in rows))
    def test_game_day_lineup_language_is_separate_and_never_confirms_participation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "blocks.csv"

            with source.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=["body_text", "block_index", "source_record_id"],
                )
                writer.writeheader()
                writer.writerow({
                    "body_text": "The official game-day lineup is confirmed.",
                    "block_index": "1",
                    "source_record_id": "lineup1",
                })
                writer.writerow({
                    "body_text": "Projected lineup for tonight's game.",
                    "block_index": "2",
                    "source_record_id": "lineup2",
                })

            report = build_review_candidates(
                source, root / "review.csv", root / "report.json"
            )

            with (root / "review.csv").open(
                newline="", encoding="utf-8"
            ) as handle:
                rows = list(csv.DictReader(handle))

            self.assertEqual(
                [row["candidate_category"] for row in rows],
                ["OFFICIAL_GAME_DAY_LINEUP_TEXT", "PROJECTED_LINEUP_TEXT"],
            )
            self.assertTrue(all(row["review_status"] == "UNREVIEWED" for row in rows))
            self.assertTrue(all(row["player_identity_status"] == "NOT_ASSESSED" for row in rows))
            self.assertTrue(all(row["game_identity_status"] == "NOT_ASSESSED" for row in rows))
            self.assertTrue(all(row["participation_status"] == "NOT_ESTABLISHED" for row in rows))
            self.assertEqual(report["evidence_claims_created"], 0)
            self.assertFalse(report["permanent_ledger_modified"])
            self.assertEqual(report["betting_status"], "NO_BET")

    def test_game_day_observations_are_separate_and_never_confirm_participation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "blocks.csv"

            with source.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=["body_text", "block_index", "source_record_id"],
                )
                writer.writeheader()
                observations = [
                    "Morning skate line rushes ahead of tonight's game.",
                    "Line combinations observed at morning skate.",
                    "The team lined up this way during pre-game warmups.",
                ]
                for i, body in enumerate(observations, start=1):
                    writer.writerow({
                        "body_text": body,
                        "block_index": str(i),
                        "source_record_id": f"observation{i}",
                    })

            report = build_review_candidates(
                source, root / "review.csv", root / "report.json"
            )

            with (root / "review.csv").open(
                newline="", encoding="utf-8"
            ) as handle:
                rows = list(csv.DictReader(handle))

            self.assertEqual(len(rows), 3)
            self.assertTrue(all(
                row["candidate_category"] == "GAME_DAY_LINEUP_OBSERVATION_TEXT"
                for row in rows
            ))
            self.assertTrue(all(row["review_status"] == "UNREVIEWED" for row in rows))
            self.assertTrue(all(row["player_identity_status"] == "NOT_ASSESSED" for row in rows))
            self.assertTrue(all(row["game_identity_status"] == "NOT_ASSESSED" for row in rows))
            self.assertTrue(all(row["participation_status"] == "NOT_ESTABLISHED" for row in rows))
            self.assertEqual(report["evidence_claims_created"], 0)
            self.assertFalse(report["permanent_ledger_modified"])
            self.assertEqual(report["betting_status"], "NO_BET")

    def test_unrelated_warmup_mentions_are_not_game_day_observations(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "blocks.csv"

            with source.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=["body_text", "block_index", "source_record_id"],
                )
                writer.writeheader()

                examples = [
                    "The Penguins Foundation will sell warm-up pucks tonight.",
                    "Fans will high-five players after warm-ups.",
                    "He suffered the injury during pre-game warmups on Oct. 11.",
                ]

                for i, body in enumerate(examples, start=1):
                    writer.writerow({
                        "body_text": body,
                        "block_index": str(i),
                        "source_record_id": f"unrelated{i}",
                    })

            build_review_candidates(
                source, root / "review.csv", root / "report.json"
            )

            with (root / "review.csv").open(
                newline="", encoding="utf-8"
            ) as handle:
                rows = list(csv.DictReader(handle))

            self.assertFalse(any(
                row["candidate_category"] == "GAME_DAY_LINEUP_OBSERVATION_TEXT"
                for row in rows
            ))

if __name__ == "__main__":
    unittest.main()
