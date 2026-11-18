# Data source register

## NHL public web API

- Base URL: https://api-web.nhle.com/v1
- Schedule endpoint: `/schedule/{date}` (weekly window rooted at the requested date)
- Scoreboard endpoint: `/score/{date}`
- Historical game endpoint: `/gamecenter/{game-id}/boxscore`
- Date format: `YYYY-MM-DD`; `now` is also supported by the current community references.
- Authentication: the referenced endpoints are currently used as public web endpoints; availability and access policy may change.
- Documentation status: unofficial/community-maintained. Do not treat endpoint paths or response schemas as a stable NHL contract.
- Initial use: schedule/game identifiers, scoreboard source capture, and post-game player/team boxscore statistics.
- Not suitable by itself for: reconstructing historical pregame knowledge, Bet365 odds, injury availability at a past decision time, or proof of a profitable betting strategy.

### Historical boxscore capture

The boxscore endpoint is requested by a specific NHL game ID. The collector checks the returned game ID, season, game type, game date, team objects, and player-stat groups before allowing a raw snapshot to be stored.

A bounded historical ingestion command discovers completed games from weekly schedule windows, deduplicates game IDs across windows, and stores their boxscores:

```bash
python -m nhl_research.cli history --start-date 2024-10-01 --end-date 2024-10-07
```

The date range is inclusive and limited to 31 days per run. Only schedule entries with completed states `FINAL` or `OFF` are selected. Identical payload hashes already in the database are skipped; changed source payloads remain append-only new snapshots. Each boxscore records its game ID as the event ID.

These are post-game observations. They do not reconstruct historical pregame knowledge, lineups, injuries, or sportsbook prices. Historical performance calculations must use only games strictly before the prediction timestamp and must not treat this dataset as evidence of what was knowable before puck drop.

### Operational safeguards

1. Capture the raw JSON and retrieval timestamp.
2. Validate the top-level response and minimum game/player identity fields.
3. If a response is malformed, fail visibly; do not record an empty or invalid response as a successful capture.
4. A retrieved schedule is a snapshot of what the endpoint returned at retrieval time, not a reconstruction of what was known before a past game.
5. Recheck endpoint behavior before relying on it in production.

### References

- Community-maintained schedule endpoint reference: https://github.com/pseudo-r/Public-NHL-API/blob/main/docs/web-api/schedule.md
- Community-maintained game/boxscore endpoint reference: https://github.com/pseudo-r/Public-NHL-API/blob/main/docs/web-api/games.md
- Unofficial API overview and caveats: https://github.com/abriggs914/NHL/blob/master/nhl_api_reference.md
