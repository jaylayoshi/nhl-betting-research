import csv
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


if __name__ == "__main__":
    unittest.main()
