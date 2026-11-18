# Data source register

## NHL public web API

- Base URL: https://api-web.nhle.com/v1
- Initial schedule endpoint: `/schedule/{date}`
- Initial scoreboard endpoint: `/score/{date}`
- Historical game endpoint: `/gamecenter/{game-id}/boxscore`
- Date format: `YYYY-MM-DD`; `now` is also supported by the current community references.
- Authentication: the referenced endpoints are currently used as public web endpoints; availability and access policy may change.
- Documentation status: unofficial/community-maintained. Do not treat endpoint paths or response schemas as a stable NHL contract.
- Initial use: schedule/game identifiers, scoreboard source capture, and post-game player/team boxscore statistics.
- Not suitable by itself for: reconstructing historical pregame knowledge, Bet365 odds, injury availability at a past decision time, or proof of a profitable betting strategy.

### Historical boxscore capture

The boxscore endpoint is requested by a specific NHL game ID. The collector checks the returned game ID, season, game type, game date, team objects, and player-stat groups before allowing a raw snapshot to be stored. Each stored boxscore records its game ID as the event ID.

Example manual capture:

```bash
python -m nhl_research.cli boxscore --game-id 2024020001
```

This captures one game's post-game record. It does not create a historical pregame snapshot, and it does not prove what information or odds were available before puck drop. Bulk historical ingestion, duplicate handling, and rolling player-form calculations will be added only after this single-game capture path is tested.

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
