# Data source register

## NHL public web API

- Base URL: https://api-web.nhle.com/v1
- Initial schedule endpoint: `/schedule/{date}`
- Initial scoreboard endpoint: `/score/{date}`
- Date format: `YYYY-MM-DD`; `now` is also supported by the current community references.
- Authentication: the referenced endpoints are currently used as public web endpoints; availability and access policy may change.
- Documentation status: unofficial/community-maintained. Do not treat endpoint paths or response schemas as a stable NHL contract.
- Initial use: schedule/game identifiers and scoreboard source capture only.
- Not suitable by itself for: reconstructing historical pregame knowledge, Bet365 odds, injury availability at a past decision time, or proof of a profitable betting strategy.

### Operational safeguards

1. Capture the raw JSON and retrieval timestamp.
2. Validate the top-level response and minimum game identity fields.
3. If a response is malformed, fail visibly; do not record an empty schedule as a successful zero-game day.
4. A retrieved schedule is a snapshot of what the endpoint returned at retrieval time, not a reconstruction of what was known before a past game.
5. Recheck endpoint behavior before relying on it in production.

### References

- Community-maintained schedule endpoint reference: https://github.com/pseudo-r/Public-NHL-API/blob/main/docs/web-api/schedule.md
- Community-maintained games endpoint reference: https://github.com/pseudo-r/Public-NHL-API/blob/main/docs/web-api/games.md
- Unofficial API overview and caveats: https://github.com/abriggs914/NHL/blob/master/nhl_api_reference.md
