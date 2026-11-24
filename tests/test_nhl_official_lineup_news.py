import unittest

from nhl_research.nhl_official_lineup_news import discover_articles

class OfficialLineupNewsTests(unittest.TestCase):
    def test_discovers_only_relevant_official_news_links(self):
        html = """
        <a href="/news/starting-goalies-tonight">Starting goalies for tonight</a>
        <a href="/news/team-wins-game">Team wins game recap</a>
        <a href="https://example.com/news/lineup">Projected lineup</a>
        <a href="/news/status-report-player-out">NHL Status Report: Player out</a>
        <a href="/news/fantasy-podcast">NHL Fantasy podcast available now</a>
        <a href="/news/goalie-rankings">Fantasy hockey top 25 goalie rankings</a>
        <a href="/news/celebrity">Celebrity guest feature reads starting lineup in locker room</a>
        <a href="/news/edge-stats">NHL EDGE stats: outlook with goalie injured</a>
        """
        rows = discover_articles(html, "2026-11-22T01:00:00Z")
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["source_publisher"] == "NHL.com" for row in rows))
        self.assertTrue(all(row["review_status"] == "UNREVIEWED" for row in rows))
        self.assertTrue(all(row["participation_status"] == "NOT_ESTABLISHED" for row in rows))
        self.assertTrue(all(not row["player_identity_status"] == "RESOLVED" for row in rows))

    def test_deduplicates_urls_and_ignores_non_news_paths(self):
        html = """
        <a href="/news/lineup-update">Lineup update</a>
        <a href="/news/lineup-update?utm=x">Lineup update</a>
        <a href="/scores/starting-goalie">Starting goalie</a>
        """
        rows = discover_articles(html, "2026-11-22T01:00:00Z")
        self.assertEqual(len(rows), 1)

    def test_rejects_non_official_index_url(self):
        with self.assertRaises(ValueError):
            discover_articles('<a href="/news/lineup">Lineup</a>',
                              "2026-11-22T01:00:00Z", index_url="https://example.com/news")


    def test_accepts_only_allowlisted_team_news_paths_and_tags_team(self):
        html = """
        <a href="/vancouver-canucks/news/lineup-update">Projected lineup update</a>
        <a href="/fake-team/news/lineup-update">Projected lineup update</a>
        <a href="/news/status-report">NHL Status Report</a>
        """
        rows = discover_articles(html, "2026-11-22T01:00:00Z")
        team_rows = [row for row in rows if row["source_team_slug"]]
        self.assertEqual(len(team_rows), 1)
        self.assertEqual(team_rows[0]["source_team_slug"], "vancouver-canucks")
        self.assertEqual(team_rows[0]["source_type"], "OFFICIAL_NHL_TEAM_ARTICLE_DISCOVERY")
        central_rows = [row for row in rows if not row["source_team_slug"]]
        self.assertEqual(len(central_rows), 1)

    def test_requires_explicit_utc_capture_time(self):
        with self.assertRaises(ValueError):
            discover_articles('<a href="/news/lineup">Lineup</a>', "2026-11-22T01:00:00")

if __name__ == "__main__":
    unittest.main()
