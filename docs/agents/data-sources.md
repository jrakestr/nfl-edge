# Data sources and ingest

## Policy
- Sim and priors use free data only: nflverse via nflreadpy, free schedule lines,
  manual prop lines. Paid feeds (Odds API, FantasyPros) are for display, edges and
  grading only.
- First pull of any nflverse dataset: print the actual column names before writing
  ingest code. If a planned column is missing, stop and report.
- Do not add `TEAM_NAMES` or `config/dk_aliases.yaml` mappings without my OK.

## nflverse schedules
- `total` = actual home+away score; `total_line` = betting O/U.
- Game identity is the row. Scores and `result`/`overtime` arrive later and must
  overwrite null; `lines-only` must not block that.
- A flexed kickoff date or time must overwrite the stored placeholder.
  `lines-only` updates `gameday`, `weekday`, and `gametime`. Teams and stadium stay.

## Odds API (`nfl-edge ingest odds-api`, Python CLI only)
- Key never goes in `web/.env.local`. Never print it or the request URL
  (`apiKey` is a query parameter).
- Writes `raw.market_lines` (`source='odds_api'`): one row per book/market/side;
  bookmaker in the dedupe key; `captured_at` = bookmaker `last_update`; one
  `fetched_at` per pull.
- Fail closed on unmapped names. Skip unmatched events unless none match.
- `ops/lines-only.sh`, `ops/week-rebuild.sh` and Actions Refresh pull
  `h2h,spreads,totals` (3 credits). One explicit pull, never a poll. A failed pull is
  soft everywhere: lines use the newest stored pull.
- `SSLV3_ALERT_HANDSHAKE_FAILURE` is a network block, not a code bug: run
  `dig +short api.the-odds-api.com` first (`146.112.61.106` = Cisco Umbrella).
- `model.market_lines_latest`: DraftKings when kickoff ≥
  `model.line_reference.effective_from` and that row has spread and total;
  otherwise nflverse. Games before that date use nflverse everywhere.
  This view is the true latest snapshot, including prices after kickoff.
- `model.market_lines_frozen_at_kickoff`: same book rule, last snapshot at or
  before kickoff. The board and `nfl-edge lines` read this view so in-game
  prices do not replace the pregame line.
- The manual market CSV is optional and used for edges only.

## DK lobby (`nfl-edge dk-fetch`)
- Every classic and showdown salary file for the week from DraftKings' public lobby
  (`ingest/dk_lobby.py`, no login) into `data/dk/` and private Storage.
- Runs in Refresh, the salaries/DFS phases and the Mac rebuild (which falls back to
  `storage pull-salaries`). Never ask for a manual CSV export.
- `dk-fetch` only writes files. The web reads `raw.dk_salaries`, filled by
  `dk-salaries --salaries-only` per slate plus `--merge-status`; Refresh, the salaries
  phase and the Mac rebuild run both after fetching.
- Same DNS block as the Odds API on Umbrella networks.

## Props
- BettingPros (`nfl-edge bettingpros --api --season S --week W`) reads
  `BETTING_PROS_API_KEY` from `.env` (header `x-api-key`, never the URL). One
  `GET /v3/props` pull for that NFL week; pages of that response are the same
  pull. Writes `model.market_props` (`source='bettingpros'`). Player id is
  `participant.id` joined to `raw.players.fantasypros_id` only. The Smart Money
  spreadsheet (`--file`) is unchanged. `FANTASY_PROS_API_KEY` is a different key.
- Board props come from `model.fair_props` (sim medians rounded to the nearest
  half), written by `nfl-edge lines`.
- Break-even ("Needs") comes from the posted price, not the de-vigged probability.
- Never invent a missing opposite price to de-vig a one-sided prop.
- Fair-line calibration is graded separately from market-priced edges.

## ESPN live (`nfl-edge ingest live`, `nfl-edge actuals-live`)
- Public scoreboard and box score. No key. Display and grading only, never the sim.
- One scoreboard pull per run. Box scores only for a live game or a final game whose
  snapshot is missing or under an hour old.
- Site summary has no safeties or blocked kicks. DST uses the core team-statistics
  endpoint (`safeties`, `kicksBlocked`, `oppFumbleRecoveries`). Skill rows use the summary.
- Team codes go through `names.TEAM_ALIASES` (WSH → WAS). Players join on `raw.players.espn_id`.
- A failed pull keeps the last snapshot and marks it stale. An unmapped stat-bearing
  player blocks that game's write.

## FantasyPros (Python CLI only)
- `FANTASY_PROS_API_KEY` in `.env` only. Pulls append to
  `raw.fantasypros_snapshots` keyed by `fetched_at`.
- `nfl-edge ingest fantasypros-status` is the inactives source: FantasyPros marks
  inactives OUT about 10 minutes after the list posts (verified week 7, 2026). Run it
  at kickoff minus 75 minutes (docs/ops.md "Before kickoff").
- `nfl-edge ingest fantasypros-news` pulls `GET /nfl/news` into
  `raw.fantasypros_news` (append-only on `news_id`, preserving `created_at` and
  `first_seen_at`). Display and qualitative research audit only; never read by
  `sim/`, `priors/`, `raw.player_overrides`, or the optimizer.
- Vendor docs (local): FantasyPros `docs/vendor/fantasypros/README.md`; TypeSafe/Jev `docs/vendor/typesafe/INDEX.md`.

## Promoting external projections (NFLGameSim, RTS, FantasyPros…)
They stay display-only benchmarks until all four hold:
1. An as-of snapshot table keyed by `fetched_at`.
2. An out-of-sample backtest over a full graded season slice that beats current
   priors on realized outcomes beyond noise, never tuned against posted lines.
3. The blend lives in `priors/` or `sim/`, shrunk toward our priors with the
   weight fit out of sample. Never a raw pass-through.
4. My explicit OK, per source and per channel.
Exception: availability enters only via `raw.player_overrides` (availability.md).
