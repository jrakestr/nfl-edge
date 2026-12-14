---
name: week-sync
description: Audit and execute all 10 weekly pipeline areas across the previous completed week (W-1 plus prior ungraded/unpriced gaps) and upcoming week (W) — nflverse stats, FantasyPros, BettingPros props & prop_edges grading, Research Lab fields, ESPN live, DK salaries & Storage, previous-week sim/grade/Elo chain, DK contest history/standings, NFLGameSim benchmarks, upcoming sim/lines, and DFS lineups. Use when the user asks to update, update all stats, catch up, sync weeks, or audit what was missed.
---

# Week Sync (`P = W - 1` + `W`)

Run on this Mac with `DATABASE_URL` unset (`env -u DATABASE_URL uv run ...`). `S = 2026`, `W = $(uv run nfl-edge current-week --season S)`, `P = W - 1`.

Hard invariants:
- **Upstream before sim**: never run `nfl-edge sim` for `W` until nflverse, DK salaries, odds, FantasyPros (status, injury-reports, projections, rankings, news, points), ESPN league, and BettingPros `--api` for `W` are pulled. If BettingPros `W` hits HTTP `429 Limit Exceeded`, stop before `sim` and report the block.
- **Pre-kickoff provenance**: never run `nfl-edge sim` on a completed week `P` (or earlier). If `model.sim_runs` has `0` rows for `P`, refresh model-independent actuals and leave `results` / `player_proj_actual` / `elo_updates` empty (`NO_SIM`).
- **Salary slate key**: always pass `--slate <key>` to `dk-salaries --salaries-only` (passing `--file` alone defaults `--slate main` and pollutes `S_WW_main`).

## Step 0: Run the 10-area audit

```bash
env -u DATABASE_URL uv run python .cursor/skills/week-sync/scripts/audit_weeks.py --season 2026
```

Use its `Status` column (`OK` | `RUN` | `BLOCKED` | `NO_SIM` | `MANUAL`) to execute every `RUN` item in the exact dependency order below, then re-run Step 0 at the end to verify every runnable row flipped to `OK`.

## Execution order (run every `RUN` area without stopping between steps)

### Phase A — Previous week `P` (and any completed week `< W` with gaps)

1. **nflverse + actuals (`raw.*_weekly`, `model.slate_actuals`, `model.player_fpts_actual`)**
   ```bash
   env -u DATABASE_URL uv run nfl-edge ingest --season 2026 --lines-only
   env -u DATABASE_URL uv run nfl-edge ingest --season 2026 --week $P
   env -u DATABASE_URL uv run nfl-edge actuals --season 2026 --week $P
   env -u DATABASE_URL uv run nfl-edge score-actuals --season 2026
   ```

2. **FantasyPros catch-up (`raw.fantasypros_snapshots`, `raw.external_players`)**
   ```bash
   env -u DATABASE_URL uv run nfl-edge ingest fantasypros-points --season 2026 --start 1 --end $P
   # Only if missing in raw.fantasypros_snapshots for $P:
   env -u DATABASE_URL uv run nfl-edge benchmark fantasypros --season 2026 --week $P
   env -u DATABASE_URL uv run nfl-edge ingest fantasypros-rankings --season 2026 --week $P
   env -u DATABASE_URL uv run nfl-edge ingest fantasypros-injury-reports --season 2026 --week $P
   ```

3. **Prior-week Props & Grading (`model.market_props`, `model.prop_edges`, `model.results`, `model.player_proj_actual`, `model.elo_updates`, `model.player_bias`)**
   - If `market_props = 0` for `P`:
     ```bash
     env -u DATABASE_URL uv run nfl-edge bettingpros --api --season 2026 --week $P
     ```
   - For **every** completed week `K <= P` that has a pre-kickoff `model.sim_runs` row AND (`ungraded-completed` includes `K`, OR `market_props > 0` with `prop_edges = 0` / ungraded):
     ```bash
     # If local draws were pruned for K's run, pull from Storage first:
     # env -u DATABASE_URL uv run nfl-edge storage pull-draws --season 2026 --week $K --run-id $RID
     env -u DATABASE_URL uv run nfl-edge props --season 2026 --week $K
     env -u DATABASE_URL uv run nfl-edge benchmark nflgamesim --season 2026 --week $K --refresh-actuals
     env -u DATABASE_URL uv run nfl-edge grade --season 2026 --week $K
     ```
   - After any new grade:
     ```bash
     env -u DATABASE_URL uv run nfl-edge player-bias --season 2026
     ```
   - If `P` has `0` `sim_runs` rows: skip `props`/`grade` for `P` and record `NO_SIM`.

4. **DK Contest History & Standings (`raw.dk_entry_history`, `raw.dk_contests`)**
   - Run folder import if `~/Library/Mobile Documents/com~apple~CloudDocs/01_Personal/DFS/DK-contest-entries` has unloaded non-empty `.csv`/`.zip` files:
     ```bash
     env -u DATABASE_URL uv run nfl-edge ingest dk-folder "$HOME/Library/Mobile Documents/com~apple~CloudDocs/01_Personal/DFS/DK-contest-entries"
     ```
   - If `2026_${PP}_main` (or earlier weeks) is still absent from `raw.dk_contests`, report `MANUAL`: export Main standings `.zip` + `dk-entries-history.csv` into `DK-contest-entries` (or run `ops/dk-ownership.js` -> `nfl-edge ingest dk-ownership`).

5. **NFLGameSim Benchmark (`raw.external_games`, `raw.external_players`)**
   - For `K` in `($P, $W)`: if `docs/nflgamesim-week${K}.md` exists and DB has 0 rows, run `nfl-edge benchmark nflgamesim --season 2026 --week $K --file docs/nflgamesim-week${K}.md`. If `data/benchmarks/nflgamesim_players_2026_week$(printf %02d $K).csv` exists and DB has 0 rows, run `nfl-edge benchmark nflgamesim-players --season 2026 --week $K --file <csv>`. Otherwise report `MANUAL`.

### Phase B — Shared & Upcoming week `W` upstream pulls (all required before `sim`)

6. **Research Lab & ESPN Live (`model.research_fields`, `raw.live_games`)**
   ```bash
   env -u DATABASE_URL uv run nfl-edge research build --season 2026 --week $P
   env -u DATABASE_URL uv run nfl-edge research build --season 2026 --week $W
   env -u DATABASE_URL uv run nfl-edge ingest live --season 2026 --week $P
   env -u DATABASE_URL uv run nfl-edge ingest live --season 2026 --week $W
   ```

7. **Upcoming `W` nflverse + Salaries & Storage (`raw.dk_salaries`, Storage `salary-files`)**
   ```bash
   dig +short api.the-odds-api.com www.draftkings.com   # 146.112.61.106 = Umbrella DNS block
   env -u DATABASE_URL uv run nfl-edge ingest --season 2026 --week $W
   env -u DATABASE_URL uv run nfl-edge dk-fetch --season 2026 --week $W \
     || env -u DATABASE_URL uv run nfl-edge storage pull-salaries --season 2026 --week $W
   env -u DATABASE_URL uv run nfl-edge phase salaries --season 2026 --week $W
   ```
   If `audit_weeks.py` shows a DB row-count mismatch on any `2026_${WW}_<slate>` (e.g. polluted `main`), delete that `slate_id` from `raw.dk_salaries` and re-run `dk-salaries --season 2026 --week $W --slate <slate> --salaries-only` + `--merge-status`.

8. **Upcoming `W` FantasyPros, Odds, ESPN League & BettingPros**
   ```bash
   env -u DATABASE_URL uv run nfl-edge ingest fantasypros-status --season 2026 --week $W
   env -u DATABASE_URL uv run nfl-edge ingest fantasypros-injury-reports --season 2026 --week $W
   env -u DATABASE_URL uv run nfl-edge benchmark fantasypros --season 2026 --week $W
   env -u DATABASE_URL uv run nfl-edge ingest fantasypros-rankings --season 2026 --week $W
   env -u DATABASE_URL uv run nfl-edge ingest fantasypros-news --limit 100
   env -u DATABASE_URL uv run nfl-edge ingest odds-api --markets h2h,spreads,totals --regions us
   env -u DATABASE_URL uv run nfl-edge ingest espn-league --season 2026
   env -u DATABASE_URL uv run nfl-edge bettingpros --api --season 2026 --week $W
   ```
   **Gate**: if `bettingpros --api --week $W` fails with HTTP `429 Limit Exceeded`, **STOP HERE** — do not run Phase C (`sim` / `lines` / `dfs`). Report Phase A + B results and the 429 block.

### Phase C — Upcoming week `W` Sim, Lines, Props & DFS (only when Phase B is green)

9. **Upcoming `W` Sim, Draw Storage, Lines & Props (`model.sim_runs`, `edges`, `verdicts`, `fair_props`, `prop_edges`)**
   Run when `W` has no sim, `change-check --week $W` prints `re-sim suggested`, or user requested a fresh sim:
   ```bash
   env -u DATABASE_URL uv run nfl-edge change-check --season 2026 --week $W
   env -u DATABASE_URL uv run nfl-edge sim --season 2026 --week $W --draws 20000 --note week-sync
   env -u DATABASE_URL uv run nfl-edge storage push-draws --season 2026 --week $W
   env -u DATABASE_URL uv run nfl-edge lines --season 2026 --week $W
   env -u DATABASE_URL uv run nfl-edge props --season 2026 --week $W
   ```

10. **Upcoming `W` DFS Lineups & Exposure (`model.dfs_lineups`, `model.dfs_exposure`, Jev audit)**
    For each unlocked slate in `data/dk/DKSalaries_2026_wk${WW}_*.csv` (or `nfl-edge phase dfs --season 2026 --week $W` when all slates are unlocked):
    ```bash
    env -u DATABASE_URL uv run nfl-edge dfs --season 2026 --week $W --site dk --slate <slate> --lineups 150
    ```
    Confirm `150` rows per built slate on the newest `run_id` in `model.dfs_lineups`.

## Final verification & output

Re-run `audit_weeks.py --season 2026` to verify, then translate the result into **plain English** (never dump raw `model.*` / `raw.*` table names, `Phase A/B/C`, `NO_SIM`, or `fail-closed` jargon at the user):
- A compact status table in plain words: `Area | Status | Plain-English state | What's needed next`
- A 3-line plain-English summary: what was updated, what was checked, and what is still waiting (and why).
