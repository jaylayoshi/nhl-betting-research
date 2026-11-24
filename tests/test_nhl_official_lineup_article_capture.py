import csv
import tempfile
import unittest
from pathlib import Path

from nhl_research.nhl_official_lineup_article_capture import (
    capture_articles, extract_article_blocks, extract_article_metadata,
)


class ArticleBlockCaptureTests(unittest.TestCase):
    def test_extracts_article_blocks_and_excludes_site_chrome(self):
        html = """
        <nav><p>Navigation noise</p></nav>
        <h1>Status Report</h1>
        <h2>Carolina Hurricanes</h2>
        <p><a href="/player/123">Nikolaj Ehlers</a> will not play.</p>
        <ul><li>Another source sentence.</li></ul>
        <aside><p>Sidebar promotion</p></aside>
        <footer><p>Footer promotion</p></footer>
        <script><p>Script noise</p></script>
        """
        self.assertEqual(extract_article_blocks(html), [
            ("h1", "Status Report"),
            ("h2", "Carolina Hurricanes"),
            ("p", "Nikolaj Ehlers will not play."),
            ("li", "Another source sentence."),
        ])

    def test_extracts_explicit_jsonld_date_published(self):
        html = """
        <html><head>
        <script type="application/ld+json">
        {"@context":"https://schema.org","@type":"NewsArticle",
         "headline":"Lineup update","datePublished":"2026-11-24T10:30:00-05:00"}
        </script>
        </head><body><p>Article text.</p></body></html>
        """
        published, source, status = extract_article_metadata(html)
        self.assertEqual(published, "2026-11-24T15:30:00Z")
        self.assertEqual(source, "JSON_LD_datePublished")
        self.assertEqual(status, "VERIFIED_OFFICIAL_PAGE_METADATA")

    def test_capture_is_staging_only_and_records_fetch_failure(self):
        class Response:
            url = "https://www.nhl.com/news/example"
            headers = {"Content-Type": "text/html"}
            text = "<nav><p>Navigation</p></nav><h1>Report</h1><h2>Team</h2><p>Player will not play.</p>"
            def raise_for_status(self): pass

        class Session:
            def get(self, *args, **kwargs): return Response()

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "news.csv"
            with source.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["article_url", "article_title"])
                writer.writeheader()
                writer.writerow({"article_url": "https://www.nhl.com/news/example", "article_title": "Status Report"})
                writer.writerow({"article_url": "https://example.com/news/bad", "article_title": "Bad"})
            report = capture_articles(source, root / "blocks.csv", root / "report.json",
                                      captured_at_utc="2026-11-22T18:00:00Z", session=Session())
            self.assertEqual(report["captured_article_blocks"], 1)
            self.assertEqual(report["article_fetch_failures"], 1)
            self.assertEqual(report["player_claims_generated"], 0)
            self.assertFalse(report["permanent_ledger_modified"])
            with (root / "blocks.csv").open(newline="", encoding="utf-8") as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual(row["review_status"], "UNREVIEWED")
            self.assertEqual(row["section_heading"], "Team")


if __name__ == "__main__":
    unittest.main()
