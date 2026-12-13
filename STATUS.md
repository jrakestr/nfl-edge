# Status

## Weekly projection learning (2026-12-13)
The 350 restored 2026 Elo ratings stay stored (mean absolute 0.65). They are not applied. `elo_k` is 0. `qb_ypa` is on. `grade_feedback_off` is `[total]`. `opponent_adjust` stays off. Nothing was zeroed.

The yards-per-attempt factor is the median game's actual rate over its projected rate. Trust follows that rate, not total yards, and the majority of games sets the sign. One large game does not flip the sign or the size. A 50/50 split has no weight.

Paired sims, same seed 2026, 2,000 draws per game. Baseline, Elo, QB yards/attempt, total, and all three. Touchdown totals and quarterback yards matched the receivers on every draw. 2025 weeks 1–18 and 2026 week 1 had no earlier graded attempts and no stored rating, so the learned forecast was the baseline. 2026 weeks 2–13 are the weeks the forecast moved. Week 14 has one final and is out. Week 9 was simulated from as-of inputs; it still has no pre-kickoff production run.

2026 weeks 2–13, 177 games. Negative means the learned forecast was closer. A channel is published only when its own error falls and the 95% game interval stays below zero.

| Channel | What it changes | MAE change | 95% interval | Publish |
|---|---|---:|---|---|
| Elo | margin | −0.118 (9.70 → 9.58) | −0.289 to +0.045 | no |
| Elo | QB yards | +0.748 (64.92 → 65.67) | +0.345 to +1.170 | no, worse |
| QB yards/attempt | QB yards | −0.685 (64.92 → 64.24) | −1.337 to −0.013 | yes |
| QB yards/attempt | fantasy points | −0.009 (4.342 → 4.333) | −0.016 to −0.002 | yes, with the yard gate |
| Total factor | game total | +0.006 (11.05 → 11.06) | −0.055 to +0.065 | no |
| All three | margin / total / QB yards | −0.126 / −0.001 / −0.181 | intervals cross zero | no |
| All three | fantasy points | −0.013 | −0.022 to −0.005 | cleared, not published alone |

Yard error is the mean of each team's most-used passer. 139 of 177 games had one. The other 38 stay out.

Private week 15, published config only (yards per attempt on, Elo and total off), not written as a forecast. Chicago at Buffalo stays 3.88 because the stored rating is not applied. Bo Nix 220.6 → 215.0 pass yards, factor 0.983. League factor 0.958, so a quarterback with no own factor moves more: Cleveland 272.5 → 255.6. Fitted total factor 0.998 stays off.

Elo and the total factor stay off. Elo made quarterback yards worse, and neither margin nor total interval stayed below zero. Rerun `results.grade_replay.replay_range` after each graded week. Do not rebuild the ratings to zero.

Baseline `nfl-edge backtest` for 2025, 18 weeks, 2,000 draws, channels off: spread MAE 2.26 (pass, bar 3), total MAE 2.72 (pass, bar 4), cover calibration monotone. Sim-vs-result margin MAE 10.15, closing line 9.72. Invariants: touchdown sums, quarterback yards, usage, points, and completion all passed. One mean-plays check failed, 2025 week 16 LV at HOU, mean 61.9 plays against 59.9 expected (gap 2.07, line is 2.0). That is the baseline sim, not a learned channel.

## Week sync on GitHub (2026-12-10)

What changed: `.github/workflows/week-sync.yml` runs `nfl-edge phase week-sync` at the Phoenix checkpoints (Saturday 20:30 final sim, Sunday and Monday and Thursday 75 minutes before each kickoff window, Tuesday 09:00 grade, Wednesday 15:00 and Friday 12:00 injury reports). The phase grades finished weeks, refreshes this week's inputs, and sims 20,000 draws only when the change check says so or the Saturday run sets `WEEK_SYNC_FORCE_SIM`. A BettingPros HTTP 429 skips the sim and still runs lines on the stored sim. Lineups are 150 per salary file. Daily 20:00 Refresh is unchanged.

What was deferred: contest standings and NFLGameSim pastes still need a file drop. The Mac LaunchAgents are untouched.

## Margin Elo walk-forward gate keeps `elo_k: 0` (2026-11-29)
- Fixed live Elo double-counting in `src/nfl_edge/priors/elo.py` (`plan_week` uses stored `mean_spread` when `run_had_elo` is true, recorded via migration `0056_elo_audit_flag.sql`), added `NFL_EDGE_ELO_K` rollback override, and added idempotent `nfl-edge elo-backfill --season YYYY [--k K]`.
- Verified end-to-end Elo → DK projection pass-through on synthetic priors in `tests/test_elo.py` (all invariants green).
- Walk-forward MAE gate across 2025 (n=272 latest backtest runs) and 2026 Weeks 1–11 (n=151 predated runs):
  - **2025**: `k=0.0` `10.1424` vs `k=0.02` `10.0873` (`-0.0551`, under `MAE_BAR=0.15`), `k=0.05` `10.1463`, `k=0.1` `10.3878`, `k=0.2` `10.9639`.
  - **2026**: `k=0.0` `9.8922` vs `k=0.02` `9.9023` (`+0.0101`), `k=0.05` `9.9650`, `k=0.1` `10.1628`, `k=0.2` `10.7670`.
- Decision: `elo_k: 0` stays unchanged in `config/sim.yaml`. A later `elo-backfill --k 0` zeroed the stored 2026 ratings; those rows were restored from the ledger (see the 2026-12-13 section). Do not run that backfill again.

## External usage blend promoted ON (`external_usage_blend: true`, 2026-11-10)
- Tested `priors/external_usage.py` out-of-sample across Weeks 5–8 (57 games, 1,333 skill player-games, 5,000 game-level bootstrap resamples) using strictly pre-kickoff FantasyPros snapshots and NFLGameSim player projections, plus 5,000-draw simulations of every game (0 invariant failures).
- Two fixes made before turning it on: (1) `load_history` and `load_external_week` now enforce strictly pre-kickoff timestamps (`fetched_at < kickoff`) from `raw.fantasypros_snapshots` and `raw.external_players` so post-game backfills (like Weeks 1–4) never leak; (2) QB carry shares stay anchored at our model's calibrated rate while non-QB carry shares blend inside the remaining team carry budget (blending QB carries had slightly hurt QB DK MAE `+0.066`; anchoring QB carries keeps QB flat `+0.002` while improving every skill group).
- Out-of-sample simulator MAE results (Weeks 5–8, paired difference vs standalone priors, 95% game-bootstrap CI — every channel beats noise):
  - **All skill DK points** (`n=1,333`): `4.746 → 4.584` (`-0.162`, 95% CI `[-0.218, -0.110]`)
  - **WR DK points** (`n=515`): `4.923 → 4.662` (`-0.260`, `[-0.349, -0.174]`)
  - **TE DK points** (`n=358`): `3.823 → 3.688` (`-0.135`, `[-0.224, -0.044]`)
  - **RB DK points** (`n=332`): `4.703 → 4.599` (`-0.104`, `[-0.206, -0.002]`)
  - **RB carries** (`n=332`): `3.581 → 3.390` (`-0.191`, `[-0.322, -0.066]`) · **RB rush yds**: `19.70 → 19.09` (`-0.61`, `[-1.13, -0.16]`)
  - **Targets** (`n=1,205`): `1.775 → 1.664` (`-0.111`, `[-0.145, -0.080]`) · **Receptions**: `1.350 → 1.286` (`-0.064`, `[-0.085, -0.044]`) · **Rec yds**: `17.27 → 16.65` (`-0.62`, `[-0.83, -0.43]`)
- Week 10 live weights learned from pre-kickoff history: 50% our model / 50% external (`~56%` FantasyPros, `~44%` NFLGameSim when present, `100%` FantasyPros when NFLGameSim players aren't pasted yet).

## Defender–offense correlation (2026-11-01)
- Every sim now splits each team's sacks, interceptions and fumble recoveries (from the opponent's draws) across its DL/LB/DB, using as-of shares from `raw.defender_weeks` (migration 0053). The split runs on its own rng stream, so offense, DST and kicker draws are unchanged. Defender rows go to `proj_players` and the parquet. Correlations are stored only for each team's top 6 defenders (`players.defender_corr_top`) against non-defenders, which took week 8 from about 7k to about 12k rows per run.
- Defenders are excluded from props, `players_complete`, player proj-vs-actual, research context, rebuild counts, the Players list and the edge-board drawer. The DFS pool needs a DK salary, so defenders never enter it. Pills show DL/LB/DB on the DST color, and the correlation strip now takes position from the sim row.
- Week 8 dry run: 697 defenders on 28 teams, mean DK 0.2, max 0.96. Defender vs opposing QB correlation runs −0.09 to +0.08, which is weak because team sacks barely move QB DK points in the sim.
- Open:
  - Shrink uses `shrink_k_usage` (uncalibrated for defenders).
  - Defender injuries are only handled by roster status ACT, because FantasyPros/DK status covers skill players and DST only.
  - 4 of 216 2026 team-weeks credit one fewer sack to defenders than the offense took (wk1 KC, wk2 CAR, wk3 JAX, wk6 ARI).
  - The defense-priors files landed in commit `47b04ac` (a concurrent agent's commit).

## Optimizer projection backtest: GPP lineups on Adjusted beat sim (2026-10-29)
- Setup: `scripts/opto_projection_backtest.py`. It reuses each week's original pre-kickoff export (`data/dfs/<run>/dk/main`) and changes only `Fpts`. Each variant gets 4 rebuilds of 150 lineups, scored against `slate_actuals`, and against full mini-MAX standings in weeks 5–6. Week 3 has no main export. Weeks 2 and 4 only have the top ~500 entries. Week 7 has no contest loaded. FantasyPros was pulled before kickoff only from week 5 on.
- Weeks 5–6, 1,200 lineups per variant:

  | Variant | Top 1% | Avg finish pct |
  |---|---|---|
  | sim | 0 | 68.7 |
  | half sim, half salary prior | 3 | 66.5 |
  | Adjusted (50/50) | 9 | 60.0 |
  | 25% sim, 75% FantasyPros | 10 | 61.0 |
  | FantasyPros only | 10 | 59.8 |

- Average lineup points by week:

  | Variant | Wk 5 | Wk 6 | Wk 7 |
  |---|---|---|---|
  | sim | 127.7 | 98.0 | 112.7 |
  | Adjusted (50/50) | 129.0 | 112.1 | 111.7 |

  Rebuild-to-rebuild standard deviation is about 1 point. The salary prior was mixed across weeks 2, 4, 5 and 6 (−3.2, +3.1, −6.4, +11.2), so it is dropped.
- The cause is the optimizer's winner's curse. In week 7 the most-used players' sim projections ran above FantasyPros (Gibbs 33.8 vs 26.2, Jalon Daniels 14.7 vs 0.5).
- Shipped with operator OK: classic mass now optimizes on Adjusted (`constructions.json` `"points": "adjusted"`), and `ingest/fantasypros.py` pulls `position=ALL` (QB/RB/WR/TE/K/DST) so DST also uses `(sim + FantasyPros) / 2` and `proj_fpts` persists the Adjusted total. Backfilled all 32 DSTs across weeks 1–8 into `raw.fantasypros_snapshots` and `raw.external_players`. The evidence is 2 contest weeks, and week 6 carries most of it. Re-grade top-1% and finish percentile once week 8–9 standings are loaded.

## Adjusted = half sim, half FantasyPros (2026-10-29)
- Out-of-sample, weeks 5–7, 747 players across 40 games: player error vs actual was 0.124 below the sim (95% CI −0.194 to −0.055). It was no worse than the sim at any position in any week. Every per-player miss correction tried made things worse.
- The Players table, the optimizer's Adjusted/Yours sources and the slate review all use `(sim + fp_fpts)/2`. It is blank when FantasyPros is missing. The review only uses FantasyPros rows pulled before kickoff.
- Open: the Blend column's inverse-MAE² weights still include FantasyPros weeks 1–4, which were pulled after the games (leaky). Next: backtest a fix for lineup overprojection on GPP metrics.

## Slate review grades Adjusted against actuals (2026-10-29)

What changed: the slate review (`/week/W/dfs/dk/{slate}/review`) gains a "Sim vs Adjusted" card: MAE and bias by All/QB/RB/WR/TE on the same players (sim > 0, an actual, and a miss from weeks < W via `missByPlayer`), a count of players left out for having no earlier week, and lineup totals with their correlation to lineup actuals under each projection (a slot with no earlier week keeps its sim number). Top scorers gains an Adjusted column. Helpers in `web/src/lib/review.ts` (`adjustedProj`, `projectionAccuracy`, `lineupAccuracy`).

What was verified: web lint, typecheck, 744 tests, build. Live numbers (same logic in Python against Supabase), player MAE sim vs Adjusted: wk5 main 5.16 vs 6.05 (n 236), wk6 main 4.45 vs 5.11 (218), wk7 main 4.44 vs 5.46 (212), wk7 full 4.35 vs 5.28 (254). Adjusted is worse in every position group, and its bias is more negative (it overprojects: wk7 full −0.26 sim vs −1.01 Adjusted). Lineup correlation with actual, wk7 full: sim −0.02, Adjusted −0.23.

What was deferred: Adjusted adds the whole raw average miss with no shrinkage, and the sim already absorbs part of that miss through `priors/calibration.py` (as-of actual/projected ratios), so the correction is counted twice. A shrunk version (miss × n/(n+k)) would need the calibration.md out-of-sample test before it replaces the column; Optimize still offers Adjusted as a point source.

## Refresh daily 20:00 Phoenix (temporary, 2026-10-29)

What changed: `refresh.yml` runs once a day at `0 3 * * *` (20:00 Phoenix) until the operator says the pipeline is stable. Web Workflow page and docs say so. `docs/ops.md` gains "Before kickoff" (DNS check, `dk-fetch`, odds, `fantasypros-status` at kickoff minus 75 minutes, re-sim when a starter is out). Wed/Fri injury step is `fantasypros-status` + `change-check`, not an overrides CSV. AGENTS.md: dk-fetch, inactives source, diagnose-before-reporting.

To restore the previous schedule, replace the one cron line with:

```
    - cron: "0 16,19,22 * * 0,1,4,5,6"   # 9:00, 12:00, 15:00 Phoenix, Thu–Mon
    - cron: "0 1 * * 0,1,2,5,6"          # 18:00 Phoenix, Thu–Mon (next UTC day)
    - cron: "35 16 * * 0"                # Sunday 1:00 ET inactives (11:30 ET)
    - cron: "0 20 * * 0"                 # Sunday 4:05/4:25 ET inactives (2:35/2:55 ET)
    - cron: "55 23 * * 0,1,4"            # SNF / MNF / TNF inactives (6:45–6:50 ET)
```

What was deferred: from 2026-11-01 (ET standard time) the Sunday 08:40 Phoenix rebuild runs at 10:40 ET, 50 minutes before the 1:00 ET inactives list, so its `sun-inactives` sim no longer sees inactives. Plist unchanged; Sundays need `fantasypros-status`, `sim`, `lines` by hand at ~09:45 Phoenix. Saturday 20:00 Refresh and Mac rebuild overlap (6 odds credits; Refresh `lines` can catch the Mac sim mid-insert for a few seconds, the Mac re-runs `lines` after). No auto re-sim after inactives; no staleness alert.

## Odds/DK blocked on the Mac's network; Refresh fetches salaries and runs at inactives (2026-10-29)

What changed: the Mac's DNS (10.7.1.60/10.7.2.60, Cisco Umbrella) sends `api.the-odds-api.com` and `www.draftkings.com` to block page `146.112.61.106`, which is the `SSLV3_ALERT_HANDSHAKE_FAILURE` in `cron-lines.log` since 2026-10-28. FantasyPros, ESPN, GitHub and Supabase resolve. No code bug. `ops/week-rebuild.sh` now runs `dk-fetch`, else `storage pull-salaries`, and treats an odds failure as soft. Refresh (`workflow._refresh`) runs `dk-fetch`. `refresh.yml` adds slots after each inactives list (Sun 16:35, Sun 20:00, Sun/Mon/Thu 23:55 UTC, set for ET standard time). Docs no longer ask for manual CSV exports.

What was verified: `tests/test_workflow.py`, `test_week_rebuild_plist.py`, `test_dk_lobby.py` 30 passed, ruff clean. Dispatched Refresh run 40952321726: odds 11 books (remaining=19835), FantasyPros injuries written, 20 week-8 DK slates fetched and pushed. `storage pull-salaries --week 8` on the Mac pulled them all, including `showdown-car-gb`.

What was deferred: Refresh pulls inactives into `raw.player_overrides` but never re-sims, so the newest run does not reflect them until a sim runs. The same Refresh logged `espn-league: loc_weekly_scores has team names ESPN no longer uses: NightmareOn39thSt` (soft, nothing written). Resolved the same day: ESPN team 1 (Jamie Clark, CLAR) is now `The Loser Squad`; renamed `fantasy.loc_teams` (1) and `loc_weekly_scores` team/opp_team (7/7), then `ingest espn-league --season 2026` wrote weeks 1–8.

## Weeks 6–7 graded, week 8 Tuesday sim + lines (2026-10-28)

What changed: the Tuesday 09:00 grade agent had logged `unreachable, skipped` since week 6, so `ops/week-grade.sh` was run by hand. Week 6 left `2026_06_HOU_JAX` (London, neutral cutoff 00:00 ET) ungraded: its newest pre-cutoff run `b464417e` was an Actions `workflow` sim whose draws existed only in Supabase Storage, and an earlier prune had nulled its `draws_path`. Draws were pulled (`storage pull-draws --week 6 --run-id b464417e…`), `proj_games`/`proj_players.draws_path` restored for that run (14 / 454 rows), and week 6 re-graded. `grade-jev` crashed in its report (conditional inside an f-string format spec); fixed in `c2fd6c2`. Week 8 sim `70d1b98f` (20k, 14/14) on HEAD with two working-tree changes committed first: `5818af8` (opportunity check allows targets ≤ pass_att under untargeted attempts; HEAD without it failed 28/28 team checks on run `e1a931f4`, which is superseded and left in place) and `c6f81fc` (an `active` override admits a non-ACT roster player and takes QB1 precedence). The uncommitted external-usage blend (`config/sim.yaml` `external_usage_*`, `priors/__init__.py`, untracked `priors/external_usage.py`) was stashed for the sim and restored after; it did not run.

What was verified: `ungraded-completed` empty; week 6 14/14 games (Brier sim 0.2917 vs close 0.2532), week 7 14/14 (0.2484 vs 0.2452). Picks week 6 11-31-0 (flat ROI −0.389), week 7 19-23-0 (−0.040); season 138-171-6 (−0.067). DFS 3868 + 9207 lineups graded; week-7 Jev: FLAG n=21 resid −2.07, KEEP n=5 +0.50, NO_READ n=39 −0.03. `pytest tests/test_sim_invariants.py tests/test_priors.py` 45 passed / 2 xfailed, ruff clean on touched files. Week 8: invariants 198/198, `lines` 3276 edges / 14 verdicts / 3942 fair_props, parity 14/14; "9 sides and 9 totals clear a 3% edge; biggest PHI +5.5 (+16.8%)".

What was deferred: two week-8 warnings — `PHI@WAS` spread gap 7.5 (fair WAS −2.0 vs market PHI favored by 5.5; check WAS/PHI QB status before trusting the PHI +5.5 edge) and `MIA` "no single active kicker". External-usage blend needs the calibration.md out-of-sample gate and an operator OK before it ships. `prune_draws` nulls `draws_path` for runs whose draws live only in Storage; a cloud run selected for grading then looks "parquet missing" until restored by hand. Mean CLV prints 0.000 every week in `grading_2026.md`. Grade agent failures: check why Tuesday 09:00 sees the DB as unreachable.

## Repeat-chalk tag + API ownership for purged contests (2026-10-24)

What changed: DK had purged the standings export for weeks 2–4 (0-byte downloads). `ops/dk-ownership.js` pulls per-player `percentDrafted` and points from the gamecenter API (top ~500 rosters) and `nfl-edge ingest dk-ownership` loads it into `raw.dk_contests` with `source='api'` (migration 0052: `source` column, `top1_rank`/`top1_score` nullable; web `top1Score` nullable, Slate review says "API load; no top-1% line"). Weeks 2, 3, 4 Main (`$175K mini-MAX`) are loaded; week 1 Millionaire loaded from the CSV the operator still had. Six-week chalk study (122 players ≥ 15% owned): bust rate (< 2.5 pts/$1k) is 42% at ≥ $7k, 49% at $5.5–6.9k, 58% under $5.5k, and 54% for 15–30% owned vs 54% for 5–15% owned — no bucket signal, so the position × salary idea is dropped. Signal is per player: Bijan (wk 2, 6), Jeanty (2, 6), Chase (1, 2, 4), St. Brown (1, 3, 5), G. Wilson (1–4) busted ≥ 2 of their chalk weeks; Gibbs, K. Walker, Lamb, A. Jones never did. `src/nfl_edge/research/chalk.py` tags a player when `own_field_sim ≥ 0.15` and he busted in ≥ 2 prior chalk weeks (as-of `week < W`); `research audit` prints `CHALK` beside the Jev verdict (verdict unchanged, zero extra Jev calls) and `research chalk --week W` prints tags plus the tagged-vs-untagged bust rate once the week's contest is loaded. Week 7 tags Bijan (projected 15%).

What was verified: `tests/test_dk_contests.py` 27, `tests/test_chalk.py` 3, `tests/test_jev_audit.py` green; ruff clean on touched files; web lint, typecheck, review tests; `npm run types:gen` committed. Live: `research chalk --week 6` tagged G. Wilson (he was not chalk in week 6's contest, so no grade row); untagged week-6 chalk bust 41% (17 players).

What was deferred: `CHALK` in the web Research Lab (it recomputes verdicts in TS from `model.jev_judgments`; tag needs a query against `raw.dk_contests` + `model.dfs_exposure`). Lineup-level lift (points with vs without a player over the full field) for weeks 1, 5, 6. Our-entry `percentDrafted` vs `own_field_sim` calibration. Tuesday checklist: export the Main standings zip before DK purges it.

## Contest history page + week bets panel (2026-10-24)

What changed: added `/history` (`web/src/lib/contest-history.ts`, `queries/contest-history.ts`, `components/history/{ContestHistory,NetBySeason,CumulativeNet,RoiByBucket,HistoryTables}.tsx`, `app/history/page.tsx`) reading `raw.dk_entry_history` with GET sport/format filters (default NFL Classic), 6 summary tiles, SVG season/cumulative/fee charts, and field-size + top-finishes tables, plus the DFS sidebar link (`config.ts`, `icons.ts`, `slate.ts`, `breadcrumbs.ts`). Added fail-closed `weekBets` (`web/src/lib/bets.ts`) and `<BetsPanel>` (`components/board/BetsPanel.tsx`, wired in `WeekBoard.tsx` above `WeekScoreboard`) gating on unstarted games, check status `ok`/`warn`, `spread_gap_vs_market`/`total_gap_vs_market` check-news warnings, and `edge >= 0.03` with quarter-Kelly and flat 1.0u stakes, or grouped withheld reasons when zero bets clear.

What was verified: `npm run lint && npm run typecheck && npm test && npm run build` in `web/` (109 test files, 739 tests, query-schema check, and production build green, covering Scenarios 1–11).

What was deferred: prop bets panel (prop lines are manual and sparse); interactive bankroll dollar input (stakes render as quarter-Kelly % of bankroll plus flat 1.0u).

## Graded player weeks were missing (2026-10-24)

What changed: `player_proj_actual.game_runs` grades a final game with no pre-kickoff run against the earliest run that projected it. Backfill wrote DET@BUF week 2 (28 players), ATL@GB week 3 (27), and all of week 4 (500). Weeks 2 and 3 only inserted games that had no rows, so stored DK p50 stayed.

What was verified: `tests/test_player_proj_actual.py` 22 passed, ruff clean on the touched files. Every final game in weeks 1–6 now has rows. Gibbs residuals: +14.1, −0.4, +15.9, −6.3, +15.1 (bye week 6). Mean miss +7.7, so week-7 Adjusted is 34.6 against a 37.5 PPR ceiling.

What was deferred: nothing on this hole. Market `model.results` for week 4 was already present (16 games) and was left as stored.

## Player usage panel on the player page (2026-10-24)

What changed: migration 0050 adds `model.player_usage_weekly`, one row per player-week from `raw.player_stats_weekly` + `raw.snap_counts` + `raw.team_stats_weekly` (counts, DK/PPR/half/standard/6-pt-pass-TD points, snaps, team dropbacks, `routes_est` = snaps × team dropback rate; display only). The player page (`/props/{game}/{player}` and `/players/{game}/{player}`) gains a "Usage and rates" card under the header: position-specific rates (points per target / opportunity / touch / snap / estimated route / rush / dropback, target and snap share, estimated routes, YPRR and TPRR) with a Season / Last 3 toggle and the player's rank among position peers with 3+ games and 15+ opportunities; the chance of each scoring band (0–5 … 30+) from the run's `fpts_ppr` histogram; a plain-English sentence on DK points the opponent allows to the position with its league rank; and a week-by-week usage table. "Up against" now reads the current season as-of the display week (it was hardcoded to 2025) and falls back to the prior season. `web/src/lib/usage.ts` holds the SQL-free band maths and labels; `queries/usage.ts` the as-of aggregation (`week < W`). The view's `database.types.ts` entry was added by hand (no Supabase CLI in the session): rerun `npm run types:gen` on the next column change. Applied to Supabase through the connector and recorded in `model._migrations` with the file's sha.

What was verified: web lint, typecheck (query-schema gate), 676 tests, build. Live queries: Waddle season 9.7 DK/g, 1.53 per target, 23% target share, 24 est. routes; defense-vs-TE ARI 19.3 (5th most), SF 9.4 (29th); rate-stat estimates land within ~0.1 YPRR of a paid charting site for Boston, Harvey and Waddle. Defense query 171 ms after `ANALYZE` on the four source tables (was 2.2 s with per-key jsonb extraction; the view now uses `jsonb_to_record`).

What was deferred: ingest for the three free charting datasets that have 2026 rows (`load_ftn_charting` first-read / catchable / drop flags, `load_nextgen_stats` receiving separation and YAC over expected, `load_pfr_advstats` drops and broken tackles) and their columns on the panel. True routes, man/zone and alignment splits need participation data, which ends at 2025; a 2016–2025 man/zone prior per player is possible but stale. Migrations 0047–0049 exist only on the operator's machine and in Supabase; push them before the next `db migrate` from CI.

## Jev DFS Lineup Audit (2026-10-24)

What changed: replaced the client-side numeric Jev rubric (`web/src/lib/research/jev.ts`, `actions/research-jev.ts`, and empty `model.research_jev_answers`) with a Python-run semantic DFS Lineup Audit (`src/nfl_edge/research/{audit_state,audit_questions,jev_client,audit,lineup_audit,auto_sync}.py`, `src/nfl_edge/ingest/fantasypros_news.py`, `src/nfl_edge/results/jev_grade.py`, migration `0047_fantasypros_news_and_jev_judgments.sql`), wired directly to `nfl-edge dfs` and `nfl-edge grade` so no manual CLI sequence is required to update `/research`. Every `nfl-edge dfs` run (manual CLI, `/workflow` button, `ops/week-rebuild.sh`, or GitHub Actions `phase.yml`) automatically runs `auto_sync.run_post_dfs_sync`: rebuilds `model.research_fields` (`week < W`), pulls `raw.fantasypros_news` (15-minute cooldown), and runs `research audit` over the slate's distinct lineup players via `typesafe-sdk` (`PINNED_JEV_MODEL = "jev-1.14.0"`), caching by `(state_hash, question_hash, model_resolved, player_id)` in `model.jev_judgments`. Every `nfl-edge grade` run automatically calls `grade-jev` for completed weeks.

What was verified: `uv run pytest` (796 passed), `uv run ruff check` (clean on `src/` and `tests/`), `npm run types:gen`, and `web/` `npm run lint && npm run typecheck && npm test && npm run build` (95 test files, 663 tests, production build green). Zero-leakage grep test (`test_zero_leakage_into_sim_priors_or_dfs_optimizer`) passes. Week 6 (`2026_06_main`) and Week 7 (`2026_07_main`) DFS builds and Jev audits ran live against Supabase: Week 7 built 150 lineups on run `45e3b699` and evaluated 60 lineup players (44 `NO_READ` with 0 calls, 16 called, 31,893 input tokens, $0.0013 USD, model `jev-1.14.0` -> 2 `VETO`, 10 `FLAG`, 4 `KEEP`; 21 lineups vetoed, 17 flagged, 12 clear).

What was deferred: per-player `?fpid=` news backfills (stayed on single feed pulls with a 15m cooldown to preserve the free-tier call budget), pairwise lineup cannibalization Nouls (v1 is per-player fan-out only), and forward grading sample accumulation (`n >= 30` per verdict class required before claiming calibration pass/fail).

## Realized-outcome calibration applied (operator override of the gate, 2026-10-20)

What changed: the operator said "just do it now", so the calibration.md gate was skipped on purpose. (1) Untargeted attempts: receivers split ~Bin(pass_att, r) targets, where r is the as-of league targets/attempt (0.953), and the QB still owns every attempt. (2) `priors/calibration.py` fits ratios of actual to projected values from `model.player_proj_actual` weeks < W (as-of): QB carries and target share by RB/WR/TE. Each ratio is shrunk n/(n+32) and clipped to 0.75–1.25. (3) The usage layer zeroes players under 10% offensive snaps in each of the team's last 3 games, unless they are depth starters or QB1. Their usage is renormalized onto the rest of the team. `priors/role.py` now holds the snap-share helpers that the DFS role filter shares. The pass-rate channel exists but is off (`calibration_off: [pass_rate]`).

What was verified: an out-of-sample test that fits weeks 1–3 and tests week 5 (29 team-games, 2,000-sample bootstrap). The fitted factors were qb_carry 0.78, RB 1.02, WR 1.03, TE 0.92 (pass_rate 0.97, unused). MAE changed as follows: targets 7.35→6.89, QB carries 2.45→2.28, TE 2.80→2.36, WR 4.58→4.47, RB 2.38→2.32. Carries with the pass-rate channel on got worse, 5.69→5.93, which is why that channel is off. **No 95% CI excludes 0**: every result is directionally right but within noise. Role zeroing, weeks 2–6: 165 player-games would be zeroed. They were projected 1.89 DK and scored 0.64 (23% had any touch), which removes ~2.3 of the ~6 DK/team-game overprojection. pytest 772 passed (the same 4 pre-existing failures: fantasypros dry-run, 3 line_reference DB tests). ruff is clean on the touched files.

What was deferred: re-run the OOS test once week 6 (and the missing week 4) are in `player_proj_actual`, and turn off any channel that fails. The pass-rate channel waits on the same check. Market-shrink of game edges is not started. The first week-7 sim picks all of this up; week-6 runs are unchanged.

## Week 6 review: kickers, DFS role filter, gated calibration items (2026-10-20)

What changed: the sim writes a K row per team from its own FG/XP draws (FG split 0-39/40-49/50+ by the as-of league mix of made FGs, ~53/27/20%; DK/FD 3/4/5 + 1 per XP; own rng stream, so other draws are unchanged); grading scores kicker actuals from `fg_made_*`/`pat_made`; completeness counts, props and bias exclude K like DST. The DFS pool leaves out players under 10% offensive snaps in their team's last 3 games (depth-chart starters, DST, K and no-evidence players kept; every drop reported). The change check counts only teams still to play (`510b758`).

What was verified: pytest 762 passed (same 4 DB-only failures), ruff clean on touched files (2 pre-existing errors in `dk_lobby.py`, `test_research_context.py`), web lint/typecheck/664 tests/build green. Week-6 WAS@SF: kicker means from run 48726f93 draws ≈ Pineiro 9.0 / Stevens 8.3 DK; role filter leaves out Jordan James, Luke McCaffrey, Van Jefferson, Craig Reynolds and three 0% depth players, keeps Sinnott/Farrell/Watkins/Brown/Juszczyk.

What was deferred (calibration.md gates; none applied): the bias table's consistent-sign channels (weeks 1,2,3,5) — team targets −9%, TE targets −19%, RB carries +16%, QB carries −27%, QB YPA −7.7%, ~12 DK/team-game projected to players with no touches (usage leak; the two usage-vector xfails). Each needs an out-of-sample backtest on a full graded slice with a bootstrap CI that excludes 0 before any parameter moves, then the operator's OK per channel. Market-shrink of game edges (model's ≥2-pt disagreements lost to the close in weeks 1–5 and week 6) needs the same study on `model.results`. `model.player_proj_actual` has no week 4 rows — rebuild it before that study. The first sim after this deploy carries kicker rows; re-run DFS on a slate only after a fresh sim.

## DFS validator, game cap, optimal-frequency (2026-10-19)

What changed: `src/nfl_edge/dfs/validate.py` re-audits every lineup against DK rules from `raw.dk_salaries` (roster shape, slot position, cap recomputed from slate salaries and compared to the optimizer's figure, at least 2 games, showdown CPT row and both teams, no duplicate player, every DK ID on the slate). `pipeline.run` calls it after re-scoring and before `persist`/upload; `dfs-cross` calls it in `write_outputs`. `nfl-edge dfs-validate --file <dk_upload csv> [--slate-id]` audits an existing file (exit 1 on any failure). `max_from_game` (null in every classic profile; showdown ignores it) fills NFL-DFS-Tools `matchup_limits` with the slate's raw `AWAY@HOME` tokens; the web mirror of `constructions.json` and its TS type carry the key. `scripts/optimal_freq.py` re-solves the classic MILP once per sampled correlated draw and writes `optimal_freq.csv` next to the slate's files.

What was verified: pytest for the dfs area (validate 16, cross-slate, wrappers, construction, export) green; web `construction` tests, typecheck and lint green. `dfs-validate` on the real week-6 Main upload (150/150 legal) and the week-1 showdown upload (150/150 legal); a forged duplicate-player row fails with the cap and duplicate rules named. Optimal-frequency gate on `2026_06_main` run `48726f93`: 1000 draws in 40 s (0.04 s/solve), 300 draws in 13 s, both inside `max_minutes`. Information gate: corr(optimal%, `own_field_sim`) = 0.92 (R² 0.84), corr with GPP-sim `win_pct` = 0.90; 300 vs 1000 draws differ by 0.6 pp on average, max 6.3 pp. Residuals above noise exist (Josh Allen +7 pp under the field, Kyren Williams −8 pp over) but the column would mostly duplicate `own_field_sim`/`win_pct`.

What was deferred: optimal-frequency stays a script; not promoted to `model.dfs_exposure` (R² 0.84 against an existing column does not clear the "adds information" gate; revisit if a graded week shows the residual predicts top-1%). `max_from_game` ships null; any value needs a backtest first. The web Optimizer's `user-optimized` CSV is audited after the fact by `dfs-validate --file`; a TS port of the validator is not built. Pre-existing ruff findings in `ingest/dk_lobby.py`, `outputs/dfs_export.py` import order, and `tests/test_research_context.py` are untouched.

## DK contest folder import (2026-10-19)

What changed: `nfl-edge ingest dk-folder <dir>` loads a folder of DK exports. History upserts first. Standings load only for a non-empty Classic file; a zip beats a matching CSV, conflicting copies and 0-byte files are not written, and an unchanged sha is skipped. Slate fit is two-way. The plan's 90% reverse coverage nulls real Main contests, because the standings player table omits undrafted salary names (the largest Main contest covers 74% of the salary file, the smallest loaded one 33%). The floor is 0.32, which keeps the five contests already stored and leaves week-5 Early, Afternoon, and Primetime with a null `slate_id`. No new index: the missing-FK query returned no rows.

What was verified: dry run then load of `~/Library/Mobile Documents/com~apple~CloudDocs/01_Personal/DFS/DK-contest-entries`. 6 loaded, 5 unchanged, 14 empty, 1 showdown skipped. `2026_05_main` is the $175K mini-MAX (416,171 entries). The other five new contests have null `slate_id`. The prior five kept their slate, top-1% line, and cash line. `ANALYZE` ran on entries, players, and slots (entries 889,275 live rows).

What was deferred: re-export the 14 zero-byte files (195648006, 195661349, 195661351, 195741865, 195786020, 195921959, 195921975, 196037580, 196037593, 196169705, 196169706, 196244272, 196244292, 196396179) and move `~/Downloads/contest-standings-196420174.zip` into the folder. 19 other Classic contests in the folder's date window have no file. Showdown is still skipped.

## Workflow plan — Phase B, phases and change check (2026-10-16)

What changed: migration 0039 adds schema `ops` (`workflow_runs`, `change_checks`; web_reader select). `src/nfl_edge/workflow.py` holds the phases (ingest, salaries, sim, lines, props, dfs, grade, refresh) as lists of existing `nfl-edge` commands; `nfl-edge phase <name> [--week] [--slate] [--draws] [--field-size] [--iterations] [--full-field] [--from]` runs one (or chains through DFS per salary file) and logs a running → success/failed row. Sim failure or a short sim runs `drop_incomplete` (not while another sim holds the lock). No Sunday cutoff. `nfl-edge change-check` writes what moved since the newest complete sim; out/doubtful/IR/suspension suggest a re-sim, questionable is listed, line moves are info. `phase refresh` = odds, nflverse lines/scores, stale-week lines, FantasyPros status, ESPN snapshot, grade finished weeks, change check (all soft but the check). `python -m nfl_edge` works.

What was verified: pytest 645 passed (same 4 DB-only failures; with a fresh local Postgres 16 and all 39 migrations, 647 passed and only the 2 `test_line_reference` view tests fail, which need seeded line rows). `-m db` recorder and change-check tests pass and clean up. `nfl-edge phase refresh` ran end to end on local Postgres: missing keys print one soft line, the run is recorded `success`, a change_checks row is written.

What was deferred: Phase C (Storage buckets for draws and salary files), D (GitHub Actions), E (`/workflow` page), F (LaunchAgent removal, docs). Migration 0039 is not applied to Supabase yet (the first Actions job runs `nfl-edge db migrate`). A sim and a run-from chain need one concurrency group per week in Actions so two sims never overlap.

## Workflow plan — Phase A, fast DFS (2026-10-16)

What changed: NFL-DFS-Tools is vendored at `vendor/NFL-DFS-Tools` (default tools path; `VENDORED.md` lists local changes). The GPP room is scaled to `config/sim.yaml` `dfs.field_size` (3000) with the same prize shape, share paid and pool-to-entry ratio (`dfs_export.scale_contest`); `nfl-edge dfs --iterations/--field-size/--full-field`, `--field` deprecated; seconds per stage printed. The classic exposure writer emits the 10-field header `parse.py` expects. Field-lineup generation is compiled with numba (same rules and draw distribution). Commits `df14dc5`..`b134245` on `claude/dreamy-davinci-s35rwi`.

What was verified: pytest 609 passed (4 failures need `DATABASE_URL`; they fail the same on `main` without a DB), ruff clean; vendored tool tests 2 passed, `RUN_SLOW=1` old-vs-new field comparison passed. Synthetic 12-game classic slate, 4 CPUs: 3000-entry room 449 s → 28 s per slate (20000-entry 76 s); synthetic showdown 3000-entry 37 s, not ported.

What was deferred: timing on a real week-7 slate and on a 2-CPU GitHub runner (plan step 15) — then decide whether to raise `field_size`; `own_field_sim` vs week 4 two-sided check; operator to run `diff -r ~/Development/NFL-DFS-Tools vendor/NFL-DFS-Tools` on the Mac and report any other local edits. Phases B–F (ops tables, `nfl-edge phase`, storage, GitHub Actions, `/workflow` page, LaunchAgent removal) not started. Plan: `/root/.claude/plans/hashed-zooming-firefly.md` in the session container only — its steps are summarized in the session; copy it before a new conversation.

## LOC league tab (2026-10-05)

What changed: web `/league` (Standings, Luck, Weeks, Week, Team, Transactions) reads schema `fantasy` only (migration 0032 grants `web_reader`; `types:gen` and `check-query-schema` now include `fantasy`). Luck is Python (`ingest/espn_luck.py` → `fantasy.loc_luck`); views 0034/0036 carry margins, ranks, running PA, pre-kickoff status, and the FantasyPros injury/points cross-check. `fantasy.loc_status_snapshots` is append-only (0033), written hourly Thu–Mon by `ops/com.nfl-edge.loc-snapshot.plist` (installed). Sidebar item "LOC league" is a plain `/league` link; no week, slate, or game strip.

What was verified: pytest 586 passed (db marker: luck/snapshot/view tests pass; 5 `test_grade_e2e` errors need the 2025 local DB), ruff clean, web lint/typecheck/test (557)/build green, all `/league` routes return 200 against Supabase. Luck sums: projected wins 24.000, luck +0.182, all-play luck 0.000 (48 team-weeks, bias 5.33, sd 28.73).

What was deferred: weeks 1–4 have no snapshot before kickoff (first snapshot was after week 4 kickoff), so those rows read "no snapshot before kickoff"; ESPN acquisitions counter vs transaction rows mismatch; CLI "weeks 3-3" label; nothing committed yet.

## FantasyPros API (2026-10-05)

What changed: `docs/vendor/fantasypros/` (OpenAPI spec, Firecrawl scrape, index). `FANTASY_PROS_API_KEY` in `.env.example` and `config.fantasypros_api_key()`. Migration 0030: `raw.fantasypros_snapshots` (keyed by `fetched_at`) and `raw.external_players` columns `pass_att pass_cmp rush_att rec fpts_std fpts_ppr`. CLI: `benchmark fantasypros`, `ingest fantasypros-rankings`, `ingest fantasypros-status [--dry-run]`; `ops/week-rebuild.sh` runs them non-fatally (status before the sim). AGENTS.md benchmark-only rule rewritten to benchmark-until-promoted with a four-part gate.

What was verified: probe of players/projections/injuries/rankings (all 200; no rate-limit headers; projections return stats for any week asked, including past, so past values are not proven as-of). Unit tests on trimmed fixtures; no network in tests.

What was deferred: promotion of anything into `priors/`; backfill of past seasons; web FantasyPros column (`fp-web-compare`); `database.types.ts` regen for the new `external_players` columns.

## Week 4 inactives re-sim (2026-10-04)

What changed: `data/overrides/2026_wk04.csv` (34 manual rows, note `nfl.com wk4 inactives …`) written from the NFL.com list of 08:45 MST for the 13 posted games; ingested with `nfl-edge overrides` (34 matched, 0 unmatched). 32 skill-position inactives set `out`; GB Jayden Reed and LA Terrance Ferguson (DK `doubtful`) also set `out` because `rosters_weekly` week 4 has them `RES`, not active (first plan read them as active; corrected). 13 DK rows were overwritten (all already out/doubtful/questionable). Re-sim `dc71af56` (`sun-inactives-final`, 20k, 16/16) replaced `977617bd`; `lines` 1026 edges / 16 verdicts / 4419 fair_props; `props` 0 lines.

What was verified: `newest-run` 16 16 == `slate-count` 16; sim_checks 249 pass / 9 warnings (spread/total gap vs market only). Every listed player has no positive `fpts_dk_mean` (0 of 34; 15 were positive in `977617bd`, e.g. Hall 11.1, Smith 13.7). Usage moved to teammates: PHI Ertz +3.9, Wicks +3.8; NYJ Wilson +6.8, Sadiq +3.7. Teams without a posted list (MIA MIN KC LV LAC SEA DEN SF DET CAR ATL NO): 186 players, max |Δ| 0.0. Largest gaps vs market: GB@TB total fair 48.0 vs 38.5, NYJ@CHI spread fair 10.0 vs 3.5.

What was deferred: DFS for `dc71af56` was not produced. The field sim runs ~100 min per slate (176k lineups at ~29/s), so early/main/full (lock 10:00 MST) could not finish; stopped at 55%, nothing written. The 08:40 cron's own `early` DFS (old run) was killed at 13 min. Late-game lists (MIA@MIN, KC@LV, LAC@SEA, DEN@SF, ~11:35 MST; DET@CAR, ~15:50 MST) not applied; LAC Kolar stays `doubtful`. IND@WAS is live; WAS QB Mariota out / Kaliakmanis not in `raw.schedules`. Moving the 08:40 job after lists post is still open.

## NFLGameSim side-by-side (2026-10-04)

What changed: `benchmark nflgamesim` parses the full pasted page (weeks 1–4) into `raw.external_games`; weeks 1–2 now take the page's numbers (originals kept as `*.prev.csv`). Grading shows week-selectable cards and "Compared with NFLGameSim" (pick accuracy, margin within 7, beat the spread; summary plus game by game).

What was verified: ours == site flags for every pasted week on ingest; pytest, ruff, `npm run lint && typecheck && test && build` green. Week 3 site 9/16, 10/16, 9/16; ours 8/15, 10/15, 7/15.

What was deferred: Thursday games (DET@BUF wk2, ATL@GB wk3) have no run before kickoff, so ours is 15 of 16; the section adds a "Site, same games" column rather than relaxing the grading rule. Week 4 finals show as ungraded until the week is graded.

## Week 3 grade + early week 4 (2026-09-29)

What changed: Week 3 finals landed (LA 26–30 DEN, PHI 7–27 CHI) and the week graded. Week 4 ran early from the four downloaded salary files (`full`, `main`, `early`, `sunmon`) as `14fa5f61` (`tue-early`, 20k). `newest-run` 16 16 == slate 16. Invariants 226/226. Lines: 762 edges / 16 verdicts / 4446 fair_props. Props: 0 market lines. Odds pull 281 rows, remaining=19970. Six salary names unmatched (Singleton, Palmer, Tinsley, Moreno-Cropper, Hibner, Ogletree); no aliases added.

What was verified: `missing-finals` for week 3 was empty before grade (0 unplayed, 0 runs without parquet; 600 DFS lineups and 9594 fair_props graded). DFS `full` and `main` wrote 150-lineup uploads under `data/dfs/14fa5f61-…/dk/{full,main}/`. Five spread/total gap warnings (GB@TB, IND@WAS, JAX@CIN, LA@PHI, NYJ@CHI).

What was deferred: `early` finished its field sim on disk at 12:38 (`gpp_lineups.csv` / `gpp_exposure.csv`) and died before the upload write when the Supabase host stopped resolving. `sunmon` never started. Afternoon, turbo, primetime, and showdown were not in the download. Saturday 20:00 still runs. Thursday PIT@CLE grades against `14fa5f61` unless a newer run exists before kickoff.

Plans: `~/.cursor/plans/nfl_edge_master_a0a368ca.plan.md` (master, in progress); earlier steps 1–4 and 7 are done (see below). Web v2 plan `nfl_edge_web_v2_b29c8aae.plan.md` through Checkpoint A. Gemini plan `gemini_three_phases_b63212b0.plan.md` — Phase 1 live on Gemini 3.x; Phases 2–3 wait on accept.

## RTS injuries + starter share (2026-09-20)

What changed: `nfl-edge rts-status --season 2026 --week 2 --file ~/Downloads/RTS-Projection-Template.csv` wrote 309 `out`/`doubtful` overrides (`rts 0 proj 2026-09-20T18:52:15Z`, RTS proj 0 + salary, RB/WR/TE only) onto 105 DK rows → 331 week-2 rows (309 rts + 22 dk kept where RTS > 0); 0 manual/claims rows touched (none existed), 30 unmatched reported (`output/rts_status_2026_2.txt`), 48 near-zero listed not zeroed. `src2_projections_2026_week02.csv` never arrived so `--second` (implemented + tested) did not run — Vidal stays 7.75. `qb.build` sets starter `qb_att_share = 1.0` unless an override dampens him (no backup OUT writes); `priors/__init__.py` threads overrides through. Re-sim `0179481e` (`rts-injuries`, 20k, 16/16) + `lines` (1632 edges / 16 verdicts / 4500 fair_props) + `props` (0 lines) + `dfs` 150 lineups × 6 live slates. Gap closed vs RTS: Taylor 14.88→16.02 (RTS 21.36, remains 5.34), Walker 12.40→14.27 (19.56, remains 5.29), Montgomery 9.90→10.41 (16.04, remains 5.63), Judkins 8.77→9.80 (14.63, remains 4.83), Dobbins 6.54→8.55 (12.25, remains 3.70). Lead backs new vs src2/RTS-file: Hampton 8.86 vs 13.4, Tuten 4.93 vs 11.8/9.5, Love 8.92 vs 12.0/11.45, JCM 6.90 vs 10.4/10.51, CMC 19.63 vs 20.4/19.47 (at RTS), Brissett 21.35 vs 15.3/15.8 (high 5.5), McBride 20.93 vs 14.8/15.93 (high 5.0). Starters +0.5–1.4 on the full share; backups now rush-only 2.3–4.6 (Fields 5.06). Metchie 6.98→7.56 (RTS 0.53) and Austin 6.08→6.40 (RTS 0.18) widened — allocation, not availability.

What was verified: `pytest` 414 passed / 2 xfailed (usage-vector gates untouched) / `ruff` clean; 4 commits (`rts-status`, `qb-full-share`, `report-status`; rerun is DB+parquet only). Star-zero matches checked against `raw.players` teams (A.J. Brown NE, Pacheco DET, Kirk SF, Pittman PIT, Marquise Brown PHI are real 2026 rosters). `newest-run` 0179481e 16 16 == `slate-count` 16; sim invariants all passed (5 spread-gap warnings only). DET_BUF keeps its kickoff-locked run for grading; no complete `sim_runs` dropped (prune skipped week 2 ungraded). Palmer (BUF 3.14) and Hunter (JAX 1.69) unmatched — reported, no alias added without OK.

What was deferred: `shrink_k_usage` untouched — the remaining ~4–6 pt lead-back gaps are the carry-share allocation issue, not this task. Two-source `questionable` dampening (Harvey/Knight/Vidal/Burks/James/Tolbert) waits on the src2 export; rerun `rts-status --second` then re-sim when it lands. QB2 rush share (the rest of backup fpts) is the same STATUS item. `test_two_passers_still_sum_to_receivers_every_draw` stays as the share<1 invariant.

## DK reference lines (2026-09-19)

What changed: DraftKings is the reference market line from `2026-09-20T00:00:00Z` (`model.line_reference` / `config/line_reference.yaml`). Games kicking off before that stay nflverse. `model.market_lines_latest` feeds edges, verdicts, the board, and `lines`. Odds-api `h2h,spreads,totals` runs on both `lines-only` (even-hour, 3 credits, ~36/day) and week-rebuild; `RecentDuplicate` is a no-op. Week-2 sat-final `bcf81a44` re-priced (96 edges / 16 verdicts).

What was verified: week-1 `4d5d8a29` stayed 96 / 16; dry re-grade kept the same `close_market_line_id` on all 16 graded games. `trackRecord` 19–28–1, ROI −0.177; `weekScoreboard` n=16 spread 6–9–1 total 8–8–0 MAE 12.50 / 12.66. All 15 open week-2 games show DK spread and total; DET_BUF stays nflverse. Latest DK vs latest nflverse numbers match on those 15; 0 sign changes, 0 threshold crosses. `pytest` 384 passed / `ruff` clean; web lint / typecheck / 435 tests / build green.

What was deferred: Sunday 08:40 `sun-inactives` still has to finish on this tree. No sim. SAT DFS `json5` crash unchanged.

## grade-web (2026-09-19)

What changed: batched `fair_props` / `prop_edges` writes (`update_from`). Finished 2026 week-1 grade (DAL@NYG, DEN@KC). `/grading` reads `model.results` (tiles from the pick set; table and calibration from last-snapshot predated rows).

What was verified: missing-finals named no games. 16 distinct `ref_id` per market_type. `close_market_line_id` unchanged on all 84 already-graded last-snapshot rows. `weekScoreboard` nGames 16; track 19–28–1 on 48 picks. Kickoff runs for the two late games still had parquet; three older runs skipped (`skipped_no_parquet`). `fair_props` 15309 rows in one statement (no hang). `pytest` persist tests + `ruff` on those files; web lint / typecheck / 416 tests / build green.

What was deferred: Brier sim vs close stays file-only (`output/grading_2026.md`) — do not reimplement in TypeScript (`season-refine`). `grade-checkpoint`. `dk_reference_lines` close picker not in the tree; week-1 grade used nflverse snapshots. No `week1-grade` commit (DB only).

## Odds API health check (2026-09-19)

What changed: one live pull `env -u DATABASE_URL uv run nfl-edge ingest odds-api --markets h2h --regions us` (1 credit, no `--force`). Wrote 234 rows / 11 books into `raw.market_lines` (`source='odds_api'`). Week-2 `odds_api` rows 100 → 265, games 13 → 16, books 9 → 11. New `fetched_at` 2026-09-20 02:08:50 UTC; new-pull `captured_at` 2026-09-20 02:05:02–02:08:40 UTC.

What was verified: **pass**. Offline `pytest tests/test_odds_api.py` 9/9. HTTP 200 (no 401/429/422). `remaining=19994`, `used=6` (cumulative header), no remaining-credits warning, `skipped=0`. At the new `fetched_at`: 165 week-2 rows, 15 games, 11 books. `2026_02_DET_BUF` has 0 rows at this stamp (Sep 13 rows still present, append-only). All 15 open week-2 games have 11 books, including `2026_02_MIA_SF`, `2026_02_SEA_ARI`, `2026_02_NYG_LA` (0 on Sep 13; not in `skipped:`, so the API simply did not offer them then). Newest run still `4d5d8a29` (`sun-inactives`, week 1): `edges_latest` 96, `verdicts_latest` 16. Board stays pinned to `source='nflverse'`.

What was deferred: full `env -u DATABASE_URL uv run nfl-edge ingest odds-api --markets h2h,spreads,totals --regions us` (3 credits = 3 markets × 1 region). Not run. No `TEAM_NAMES` or matching change. No commit.

## Schedules upsert + Tuesday grade (2026-09-13)

What changed: `schedule_writes` updates `away_score`/`home_score`/`result`/`total` (score sum)/`overtime` on existing rows; betting columns stay put. `nfl-edge lines` withholds a missing spread edge instead of raising. `edges_latest`/`verdicts_latest` pinned to `source='nflverse'`. `lines --close` pins each game to the last pre-kickoff nflverse snapshot and marks `backfilled`. `com.nfl-edge.week-grade` Tuesday 09:00 Phoenix (`ops/week-grade.sh`, `output/cron-grade.log`); no `RunAtLoad`.

What was verified (Supabase, `DATABASE_URL` unset):
- Ingest 2026 week 1: `inserted=0, updated=12, line_snapshots=0`. Finals 14/16. Still open: `DAL@NYG` (SNF), `DEN@KC` (MNF).
- `lines --close --run 4d5d8a29-…`: 7 new backfilled verdicts (`NE@SEA`, `SF@LA`, `BAL@IND`, `CHI@CAR`, `CLE@JAX`, `NO@DET`, `NYJ@TEN`). The other Sunday games already had a live row at that close snapshot (`insert_ignore`). `54ac9015` live verdicts unchanged (16 games, `backfilled=false`).
- Grade wrote `model.results` before hanging in per-row `fair_props` UPDATEs (killed; not this plan). Assignments: `bf9a11f4` → TNF + Melbourne (36+42 rows, `predated=true`); `4d5d8a29` → 12 Sunday finals (768 rows, `predated=true`); 2 unplayed skipped.
- CLV is **not** 0 on every non-ML row (564 non-ML, 42 at 0, 522 nonzero). Expected: grade walks every snapshot, not only the close. Even on the close id, probability CLV is not uniformly 0.

What was deferred: Saturday `json5` DFS crash; `prop_grade`/`grade_fair_props` one-`execute`-per-row over Supabase; Monday job; sim rebuild; CLV retune. Tuesday agent will refuse week 1 until both remaining finals land.

## Lookback Phase 1 (2026-09-12)

Local only. Did not publish over the live 2026 week-1 run. `python -m nfl_edge.results.lookback_report`.

What changed: history window is three prior seasons + current (`week <> 18` on every season < S). Recency is `w = 2 ** (-age_weeks / H)` with **H = 6**. Shrink `n_eff` is Kish `(Σw)² / Σw²` on the weights that enter the rate. Every `shrink_k` retuned on 2024+2025 OOS realized rates (not lines). `shrink_k_qb_att` / QB-factor scoring **excluded MIA, CLE, NYJ, CIN, LV, ATL, WAS, MIN**.

What was verified (local Postgres, 2020–2025 history):
- Weight mass at H=6 (2026 week 1 team-games): 2023 **1.369%**, 2024 10.917%, 2025 87.714%. S−3 < 2% — honest window is two seasons.
- 3-season incumbent: raw 51 vs Kish 21.78 at H=8 (λ 0.944 → 0.879); at live H=6 Kish 16.73 (λ 0.848).
- shrink_k old → new: usage 3→1, targets 40→30, carries 60→5, qb_att 150→400, team 4→8, qb_share 3→6.
- Lamb: 12 raw / share 0.236 → Kish 12.64 on 44 raw games / share 0.223.
- Watson: 0 att, fill-to-league 7.028 / 6.238, factor **1.127** → 387 att, 6.519 / 6.411, factor **1.017**. Zero 2025 att no longer fills to league once 2024 exists.
- 32-team factor (includes the eight): before min/med/max 0.960 / 1.016 / 1.137, starter-change factor>1 = 5/8; after 0.953 / 1.011 / 1.129, 10/12 (wider lookback changes who is “lookback QB”).
- pts_gap vs market implied team total: **+0.88** on `f049d136` (20k) → **+1.05** local 5k, not published. Local `raw.player_overrides` is empty and `schedules.location` is missing (Melbourne treated as home HFA).

What was deferred: league-replacement QB baseline; Dirichlet / usage-vector k sweep (xfails stay); live 2026 week-1 rebuild (after Tue 2026-09-15 grade); Phases 2–4; tuning H against YPA or lines.

## Surface sim diagnostics (2026-09-12)

Shipped (`405d6da` and the six todos before it). Drawer Why reads `model.run_team_inputs`; MIA is Willis 35 att vs Tua 384, factor 1.137. `WeekBoard` stays a server component (`/week/[n]` First Load JS 788,702 uncompressed; shared shell 505,052).

Uncommitted `web/src/components/board/WhyExplain.tsx` is Gemini-phase working tree, not the diagnostics ship. If `npm run lint` goes red there (`react-hooks/set-state-in-effect` on the drawer fetch), do not debug it as a board or checks-panel regression. Lint is green as of this writing (the `setBusy` effect is gone); typecheck / 301 tests / build are green on the committed diagnostics.

20:00 `ops/week-rebuild.sh` is Python CLI only. Uncommitted `web/` does not touch the job. Tonight's checks after the run: Penix `00-0039917` still `out`; newest-run `dfs_exposure` leverage two-sided (a few above the field, a long tail below — all-negative means stop).

## Gemini three phases (2026-09-12)

What changed: `model.llm_calls` / `model.usage_claims`; server-only Gemini REST client; per-phase models (`explain` → `gemini-3.5-flash-lite`; `claims` / `optimize-nl` → `gemini-3.8-flash`; no global `GEMINI_MODEL`, no `gemini-3.1-pro-preview`). Explain join over `run_team_inputs` + `proj_games` + market; `nfl-edge lines` insert-if-absent backfill; claims paste route (no URL fetch); optimizer phrase compiler. Nothing in `sim/game.py`, `sim/players.py`, or the ILP path. `GEMINI_API_KEY` copied into gitignored `web/.env.local` and Vercel as a sensitive server env on production / preview / development (never `NEXT_PUBLIC_`).

What was verified: `models.list` returned 50 models / 40 `generateContent` IDs; both `gemini-3.5-flash-lite` and `gemini-3.8-flash` are callable. AI Studio Rate Limit (`aistudio.google.com/rate-limit`, jrakestr@gmail.com Pro) shows **No Cloud Projects Available** — live RPM/RPD rows are not visible until a Cloud project is imported. Official docs still have no free-tier RPM/RPD table. Third-party / forum measurements (not this project's row): Flash-Lite ~15 RPM / 500 RPD; `gemini-3.8-flash` ~5 RPM / **20 RPD**. Phase 1 stays on Flash-Lite. Phase 2 should batch documents rather than one call per paste if that 20 RPD holds.

First drawer pass failed on substance (payload recitation, snake field names). Prompt/schema retuned: `{driver, evidence_strength, sentences}`, snake reject, numeral guard accepts rounded values and percents from payload ratios, `pts_gap` added per side. Cache requires the new shape so old recitations are not served. Live: MIA thin · Willis 14% vs Tua (35 vs 384), 6.4 above implied 18.75; IND strong · 5.9 above implied, 2.46 ppd vs league 2.15, Jones 384 is a full-season sample so the gap is the prior. Prompt pins one-decimal points / two-decimal ppd / whole percents; lookback baseline not "expected"; no "raw"; evidence describes, does not endorse. Cache hits on reopen.

What was deferred: Phase 2 / 3 live checkpoints. Import a Cloud project in AI Studio if you want the live quota table. Do not Promote claims. Do not Generate from a parsed phrase until you say to. If 3.8 Flash is 20 RPD on this key, stop and report cost rather than upgrade or silently switch models.

## Week rebuild (2026-09-12)

## Week rebuild (2026-09-12)

What changed: `ops/week-rebuild.sh` re-applies `data/overrides/${SEASON}_wk${WW}.csv` after both `dk-salaries` and before sim; newest-run now checks player-game coverage and the sim fails closed on a missing usage team.
What was verified: `tests/test_week_rebuild_plist.py` (3) plus prune / sim-lock / slate-partial / slate-parquet (17). launchd will run this file at 20:00, not HEAD-from-last-week.
What was deferred: the injury plan's one-shot `nfl-edge overrides` apply if DK ingest has not run yet — 20:00 will apply the CSV itself before sim.

## DFS exposure parse (2026-09-12)

What changed: `parse_exposure_csv` reads by position (classic 8-header/9-data contract); `model.dfs_exposure` is `own_ours` / `own_field_proj` / `own_field_sim`; leverage is ours minus realized field.
What was verified: `tests/test_dfs_wrappers.py` (15) and ruff; web lint/typecheck/test/build. `stackCorrelations` cutoff is `own_ours >= 0.07` (measured: old `sim_own>=0.2` CTE 26–39 on main; `own_ours>=0.2` is 13–15).
What was deferred: live-week `nfl-edge dfs` rebuild; NFL-DFS-Tools writer patch (name Salary/Fpts, emit Proj. Own%, then `len(header)==len(row)`). Leverage stays off the stack-suggestions plan. Pre-0018 rows keep shifted values in `own_ours`; the panel hides them when `own_field_sim` is null. After tonight's rebuild, leverage must be two-sided (a few well above the field, a long tail below). All-negative again means the parse is fine and something else is wrong — stop before those numbers inform a lineup.

## Optimizer stack suggestions (2026-09-12)

What changed: Optimize shows same-game partners ranked by `corr × fpts_dk_sd` when anyone is locked; Players gained ceiling and position ranks. Leverage stayed off.
What was verified: web lint, typecheck, test, build. Require in stack wrote the pair; five generated lineups all contained Allen + Moore; two locked QBs returned "2 quarterbacks selected; a classic lineup has room for 1".
What was deferred: Leverage column and sort until a `dfs` persist writes the three named own columns.

## Week 1 live (2026-09-12)

TNF + Melbourne graded against kickoff-locked run `bf9a11f4` (`predated_kickoff`). Board hides live picks on started games; scoreboard is ATS 0–1–1, totals 0–2–0, margin MAE 13.5, total MAE 20.3. `origin/main` at `1c5b224`. Sat 20:00 rebuild path is lines → props → dfs. Sun 08:40 full ingest lands Saturday scores; no manual ingest needed before Tue grade. Local Docker is behind 0013/0015/0016/0017/0018 — `nfl-edge db migrate` and confirm pending is empty when it next comes up.

### Usage allocation — hold k=3 through Tuesday (2026-09-12)

`shrink_k_usage` stays at 3 this week. The Tuesday k=0 fallback for week 2 does **not** depend on the gated sweep: if the vector operator is not ready by then, k=0 ships on the backtest already run — 2025 week 2 was the worst week at k=3, and k=0 was better there on both channels. Honest cuts split the problem: at k=3, prior-season target bias is −2.8 pp and carry bias is −7.2 (pred-k3: −3.4 / −10.7). Receptions are mostly volume (team rec p50 18.2 vs 2025 team-game median 21); carries are allocation. Week 1 is not worse than the average (tgt −2.5 / car −4.0); weeks 2–17 carry bias is −7.5 and 2025 week 2 was the worst single week. Gates (both `xfail(strict=True)` until the usage-vector operator; do not loosen the bounds): `test_wr1_renorm_delta_independent_of_room_size` (room-size slope ≈ 0) and `test_many_games_negligible_carries_get_negligible_share` (2 carries / 11 games must stay under 1%, not inherit the RB mean — the Saylors / n_eff-in-games half). Either can pass while the other fails; they are separate halves. When **both** go green, re-run the k sweep — not before. If a positive k wins, the new target carries information and the formulation is sound. If k=0 still wins with a flat slope and Saylors at 1%, the vector target is biased too and there is a third thing to find. DET week-1 ACT RBs: Gibbs / Saylors / Vaki; only Gibbs has carry volume (224 vs 2 / 1); Montgomery is HOU. Primary fat-end check is IND 2025 (Taylor, mean renorm Δ −12.9 / bias −24.1); CLE is the committee illustration only. Player-week OLS n=565, week FE, 30 clusters: alone, delta +0.41 (wild p=0.10) and count −3.8 pp/RB (wild p=0.022); jointly neither survives (delta +0.25 p=0.38, count −2.8 p=0.15). Post-fix test is the count coefficient, not the delta (it becomes degenerate). Pre-registered 2026-09-12 in `tests/test_priors.py` (`POST_FIX_COUNT_COEF_*`, next to the xfails): PASS if |coef| ≤ 1.9 pp and the 95% cluster CI covers 0; FAIL if |coef + 3.8| ≤ 1.4 (holds near −3.8); anything in between is underpowered — more weeks, no verdict. Weekly SE of star-RB bias is 2.8 pp; band the post-fix week trend at ±3 pp. Volume (`neutral_pass_rate`, plays) can start in parallel. Leave Lamb alone.

### Tuesday 2026-09-15 — volume decomposition (do not touch a parameter on two games)

Both finals came in far under on totals (45.3 vs 23, 52.2 vs 34) while receptions props lean the other way (too few catches). Opposite leans argue against a global scale problem. After sixteen games are graded, put **projected vs actual** next to each other for all four, plus sacks:

- drives
- plays per drive
- neutral pass rate
- pass attempts
- sacks (attempts = dropbacks − sacks; an inflated sack rate drags attempts without moving anything else)

Read: plays right + attempts low → pass rate. Plays low → pace, further upstream, and that would also move points. Attempts low + points high localizes the error in the drive → play → attempt chain.

Tighter localization from the 32-team board (run `f049d136`, 2026-09-12): mean gap vs market implied team total is **+0.88 pts/team** (~1.8 pts of total per game). That sits next to the volume finding (team rec p50 18.2 vs 2025 team-game median 21, ~13% light). Both can be true only if **points per drive is too high while drives and plays are too low** — the two errors compensate, which is why totals looked roughly sane while every player projection ran light. Do not treat the two graded TNF/Melbourne unders as the evidence; n=32 against the market is.

### QB-channel target (2026-09-12) — do not patch three times

`spread_gap_vs_market` on `f049d136` is two games, two diagnoses. MIA/LV and CLE are **bugs, not bets**. IND/BAL is a genuine disagreement (2025 IND 436 points; market has them at 22 against BAL) and should be graded.

Mechanism confirmed on the eight Week-1 starter changes: Pearson(factor, pts_gap) **0.71**; changed+factor>1 mean gap **+3.01** vs changed+factor≤1 **−0.55**. The estimator is one-sided. `qb_ypa` shrinks toward league, then divides by the departed starter's team YPA, so a small-sample or missing-sample replacement cannot say "downgrade" — Cleveland is the sharper case (Watson 0 attempts in the 2025-only window → fill-to-league 7.03 / Sanders 6.24 = factor 1.127). Miami at least has 35 attempts at 12.06 YPA (λ=0.19, factor 1.137). Cooper Rush (52 att at 5.83 → 6.72, factor 0.97) shows the other half: a clamp at 1.0 when att are low stops the inflating direction only. The fix is the target (league replacement baseline), not `k`.

The same single-season lookback (`season = S-1` at week 1) produced three symptoms: Lamb's twelve-game injured 2025 as WR1 baseline, Watson's entire 2024 body of work invisible, and small-sample QBs shrinking toward whoever they replaced. **Multi-season lookback with recency weighting is its own item** — do not patch the three symptoms separately. A one-line interim (factor = 1.0 when attempts are zero) is independent of that and of the clamp; nothing ships before the Sunday slate.

## Web v2 — Checkpoint A (2026-09-07)
- Contrast, position pills, Lucide metrics, DataTable URL state, collapsible 216/64 sidebar, `Week 1 › Lineups › DK Main` crumbs, glass shell + field gradient. Prop detail game log is DataTable (`syncUrl={false}`).
- Preview (Deployment Protection on): https://nfl-edge-e7zp5ltd1-transit-trends.vercel.app — `/week/1`, `/week/1/dfs/dk/main`, `/week/1/players/dk/main`, `/props`, `/week/1/optimize/dk/main`. `npm run a11y` (axe via Playwright) found no `color-contrast` violations on those five pages.
- Session-pooler `EMAXCONNSESSION` (pool_size 15) can 500 preview pages under parallel hits; a11y runs one worker with retries. Player library and browser ILP are Part B.

## Phase 2 — DFS (2026-09-06)
- Week 1 DK Main + Full on run `e7a5ff4e` (histograms, 20k): 150 lineups each with win%/ROI in `model.dfs_lineups` / `dfs_exposure`. Upload CSVs at `data/dfs/e7a5ff4e-…/dk/{main,full}/dk_upload.csv`.
- `nfl-edge dfs --slate` is required. `nfl-edge grade` skips DFS until `player_stats_weekly` exists for the week (`dfs: skipped (scores unpublished)` on 2026 wk1).
- Preview: https://nfl-edge-902bjznuh-transit-trends.vercel.app — `/lineups` Week 1 DK Main (150 LineupCards, export, exposure), `/games` sim-score table (16 games). Deployment Protection on. RunBadge footer still says "no run loaded" on those two routes (shell footer); data is in the page body.

### Checkpoint 2
- 150 Week 1 DK Main lineups in `model.dfs_lineups` with win%/ROI; DK upload CSV produced; lineup review and games page render locally and on the preview URL above.

## Phase 3 — props (2026-09-08)
- `model.fair_props` on run `bf9a11f4` (neff-split, 20k): 4140 rows (460 players × 9 stats). Fair line = parquet median on a hook; P(over) from parquet. Anytime TD is P(rush_td+rec_td ≥ 1) stored as probability, shown as American. `nfl-edge lines` writes fair_props then prop_edges.
- Market overlay: 2 `market_props` / 4 `prop_edges` (Gibbs rush 83.5, St. Brown rec 77.5). CSV is optional; `/props` reads `fair_props`. Enter-a-line inserts `market_props` (web_reader INSERT grant in 0011). Edge fills on next `nfl-edge lines`.
- `nfl-edge grade` grades fair_props as a calibration set vs `player_stats_weekly`, separate from market edges; still `props: skipped (scores unpublished)` until Tue 2026-09-15.
- Showdown on the same run: `data/dk/DKSalaries_2026_wk01_showdown.csv` → `2026_01_showdown` (136 rows, 108 matched; Boutte unmatched OUT, no alias). 150 CPT+FLEX lineups. Upload `data/dfs/bf9a11f4-…/dk/showdown/dk_upload.csv`.

### Checkpoint 3
- `/props` is the model-props board (FairPropsIndex): DK pts default sort, STAT_ORDER, Enter a line. Detail uses persisted fair `sentence` until a market line exists. Preview https://nfl-edge-e7zp5ltd1-transit-trends.vercel.app (run `bf9a11f4`). Phase 4 waits for `nfl-edge grade --season 2026 --week 1` on Tue 2026-09-15.

## Phase 1 — web app (2026-09-06)
- Linked `web/` to Vercel project `transit-trends/nfl-edge`. `DATABASE_URL` is the session pooler (IPv4) on Production and Preview. Direct `db.*.supabase.co` does not resolve on Vercel.
- Preview (Deployment Protection on): https://nfl-edge-dj28g8tlj-transit-trends.vercel.app — `/` → `/week/1`, 16 VerdictCards, RunBadge `run 5823f7 · … · 20k`, week summary, same payload as local. Run `5823f735`.
- Local `npm run dev` on :3100: same board; Table view tiles include “No graded weeks yet”; `/props/nope/nobody` is “Player not found”, not 404.

### Checkpoint 1
- UI reads `model.verdicts_latest` / `model.edges_latest` for 2026 week 1 from Supabase. Five warn games are ARI@LAC, BAL@IND, DAL@NYG, MIA@LV, NYJ@TEN. `vercel --prod` left for after this tick if the stable domain should match.

## Phase 0 — operations (2026-09-06)
- ops-cron (3a21561): LaunchAgent template `ops/com.nfl-edge.lines-only.plist` + `ops/lines-only.sh`. Cadence: every 30 min through 2026-09-13 23:59 PT, every 2 h after (wrapper no-ops off the even-hour grid). Overlap swap: bootstrap `com.nfl-edge.lines-only-swap` before bootout of the old 4h calendar agent, then bootstrap the new label, then bootout the swap. `scripts/` plist removed.
- ops-overrides (400fdd4): `nfl-edge overrides --season --week --file` → `raw.player_overrides`. Matcher in `ingest/names.py` (gsis_id, merge_name/display_name + team + position, DST nick/city, `config/dk_aliases.yaml`). CSV documented in `docs/ops.md`. Weekly runbook is an ordered command list.

### Checkpoint 0
- LaunchAgent `com.nfl-edge.lines-only`: `run interval = 1800 seconds`, `runs = 1`, `last exit code = 0` (RunAtLoad ingest at 2026-09-06 12:33:57 MST, `line_snapshots: 0` — nflverse unchanged). Next fire ~12:33:57+1800s = **13:03:57 MST**.
- Two-row fixture `tests/fixtures/overrides_two_row.csv` against Supabase: wrote Mahomes `00-0033873` out (usage_multiplier 0) and Gibbs `00-0039139` questionable (1.0). Test rows deleted after the select so Week 1 priors are not zeroed. `raw.player_overrides` count 0. `raw.market_lines` 1820.

## Step 4 — game lines and edge (2026-09-04)
- migration-edges (26932ce): 0004 re-keys `model.edges` to `(run_id, market_line_id, market_type, side)` + `price`, `p_push`, `hold`; view `model.edges_latest`; `model.verdicts (run_id, game_id, market_line_id, payload jsonb)`.
- tests-edge (a96e5d7): 44 spec tests for odds/de-vig/Kelly/snapshot edges and the verdict grammar, written first, all failing against stubs.
- market-edge (4a548e2): `market/edge.py` — reads `{game_id}.game.parquet` once per game, six rows per market snapshot, `model_prob` = P(win | no push), two-way de-vig, quarter Kelly at the offered price (null odds → −110), `insert_ignore`; parity vs `proj_games.p_home_cover_market` (push = half) 14/14 on 2025 wk10, 16/16 on 2026 wk1. Edge config block in `sim.yaml` (this changes `config_hash` for runs after this commit).
- outputs-lines (b7c9544) + cli-lines (811d3f4): `outputs/lines.py` pure verdict generator (three sentences, Side/Total/Home-wins chips, week summary, invariant-failed game withheld), `config/teams.yaml` (shared-city teams read "the Jets/Giants/Rams/Chargers"), `outputs/lines_io.py` + `nfl-edge lines --season --week [--run] [--json] [--min-edge] [--recompute]`; one `model.verdicts` row per game at the latest snapshot, same idempotency as edges.
- ingest-prekickoff (4873521): seasons ahead of nflverse's date guard load what exists (stats/opportunity/snap_counts skipped with a message; rosters from the preseason roster file); `ingest --lines-only` without `--week` snapshots the whole season and adds missing schedule rows; the live ECR feed (`load_ff_rankings("week")`: `page`, `fantasypros_id`, `player_name`) is normalized to the archive shape — it had never been exercised and would have crashed on the first live Tuesday. `qb.load_starters` keeps string dtypes when no starters are announced (empty result → Null dtype → concat error; found on the first 2026 build). Roster-team review passed: Walker SEA→KC, Etienne JAX→NO, Dowdle CAR→PIT, W. Robinson NYG→TEN all sit on their 2026 team with history keyed by `player_id`; every team's target/carry shares sum to 1.000; 32/32 teams have one QB1 from the depth-chart fallback (schedules has no announced Week 1 starters yet).
- lines-cron-doc (ee532de): `docs/ops.md` — snapshot cadence, weekly order, provenance; README points to it. Installed 2026-09-06 as LaunchAgent `com.nfl-edge.lines-only` (cron daemon not running on this Mac).
- test-e2e-lines (7a0b88b): `tests/test_lines_e2e.py` under a `db` marker (excluded by default; `pytest -m db`).

### Checkpoint C — Week 1 (Supabase; first run on local Postgres, see below)
- Supabase run `5823f735-0431-4faf-b175-edb980…` (git `29386d8`, 20k draws): `nfl-edge lines --season 2026 --week 1` prints the week summary and 16 verdicts; `model.verdicts` = 16 rows, `model.edges` = 96 (16 snapshots × 6), parity 16/16, invariants 224/224, warnings 5/32 — the same five games and the same summary sentence as the local run below.
- Local Postgres run `3d4fe1c7-0c26-4d10-86ce-ef29ff02f0dc` (`nfl-edge sim --season 2026 --week 1 --draws 20000`): 16 games, invariants 224/224, 7.7s. Warnings 5/32: spread gap > 4 on ARI@LAC (fair 6 / market 10.5), BAL@IND (3 / −3.5), DAL@NYG (2 / −2.5), MIA@LV (−3 / 3.5); total gap on NYJ@TEN (46 / 38.5).
- `nfl-edge lines --season 2026 --week 1` prints the week summary and 16 verdicts; `select count(*) from model.verdicts where run_id = '3d4fe1c7-…'` = 16. Summary: "11 sides and 13 totals clear a 3% edge; the biggest is Over 38.5 (+19.0%)". Those counts are what a lookback-only model produces against opening lines with a 2.6-point MAE to the close; the backtest says they do not cash. Grade them in Step 7, do not bet them.
- Observed snapshot cadence: exactly 1 `raw.market_lines` row per 2026 game so far (nflverse opening numbers; two `--lines-only` pulls an hour apart were no-ops). Closing-line resolution is unknown until the cron runs through a game week — record it here before Step 7 leans on "closing line".
- Week 18 rester note: 14 teams' season QB1 threw < 10 passes in 2025 wk18 (BUF, KC, PHI, LAC, GB, IND, ATL, NYJ, TEN, LV, MIA, and injury-return cases CIN/SF/WAS). For those teams the Week 1 model-minus-market spread averages −0.6 points vs +0.5 for the other 18 (team perspective, n = 14/18); the largest single gaps are LV −6.5, LAC −4.5, BUF −3.5. Directional evidence that the 2025 wk18 rows drag resting teams' priors down, not proof (opening lines, one week). Added to priors-refine below.

### Supabase bring-up (supabase-bringup, 2026-09-04 late)
- Credential: the reset password authenticated once its `@` and `!` were percent-encoded in `.env` (the URL had two `@`). Rewritten in place; never printed. Run every command with `DATABASE_URL` unset in the shell — an exported local DSN silently overrides `.env`.
- `db migrate` applied 0001–0004 on an empty database; `backfill --start 2020 --end 2025` took 3m20s over the network (41s local). `db counts` diff vs local (`output/counts_local.txt` / `output/counts_supabase.txt`, gitignored): 62/62 raw table-season pairs identical, including `depth_charts` 2025 (554,215) and 2026 (496,713); `market_lines` 1,805 both sides.
- Two fixes surfaced by the remote, both in `db.py`/`cli.py`: `db counts` on a database with no tables raised (`concat empty list`) — now prints an empty table and says to migrate; and the first `sim` died at Supabase's 2-minute `statement_timeout` in `priors/depth.load_depth` because the bulk COPY left `raw.depth_charts` (1.24M rows) with no planner statistics. After `analyze` the same query runs in 1.6s; `_write` now analyzes a table after any write of ≥ 10,000 rows so a fresh backfill never depends on autovacuum timing.
- `ingest --season 2026 --week 1` then `ingest --season 2026 --lines-only`: 272 schedules, 112 opening snapshots, 2,945 preseason roster rows, 496,713 daily depth-chart rows, 682 live-ECR rows; stats/opportunity/snap_counts skipped with the season-guard message. Snapshot cadence on Supabase: still 1 per game.

### lines-refine (display items done in Step 7; Kelly cap still trailing)
- Displayed spread/total now use `mean_spread`/`mean_total` when present (median stays for P(cover)/P(over)). Sentence 1 on the fresh 2025 wk10 run reads "by 5.9 points" not "6.0".
- Line-moved-since-sim clause and `market.moved_since_sim` are in the payload; 2025 wk10 has one snapshot so the clause does not fire.
- `model.verdicts_latest` exists (0005). Chips carry `market_type`/`side`; `calls.cover` is structured (`pays` / `does not pay` / `coin flip`).
- Kelly is still per-market and ignores correlation between a game's spread and moneyline; cap per-game exposure stays in `grade-refine`.

### priors-refine additions from this step
- Exclude or downweight prior-season Week 18 in `history_where`/`with_weights` (resting starters; wk18 MAE 4.75 in the backtest, and the Week 1 rester gap above).
- Announced starters: `schedules.*_qb_id` is empty pre-kickoff; the depth-chart fallback carried Week 1. Re-run `ingest` Wed/Sat so the QB channel picks up announced starters.

## Step 7 — grading (2026-09-06)
- migration-results (e0121e0): 0005 re-keys `model.results` to `(run_id, market_line_id, market_type, side)` with line/price/CLV/pnl columns, `proj_games.mean_spread`/`mean_total`, view `model.verdicts_latest`. Applied locally and on Supabase (empty `results` both sides).
- lines-refine-display (75ef9fc): mean display with median fallback; moved-since-sim; structured chip/call fields. Fresh sim required for mean columns; older runs fall back to the median.
- tests-grade (6bf2e26) + results-grade (63fb129): 40 spec tests then `results/grade.py` (`outcome`, `pnl`, `clv_points`, `pick_close`, `grade_snapshot`, `run`). `infer_schema_length=None` on the results frame so runs without verdicts (null `verdict_call`) can share a table with runs that have `pays`.
- cli-grade (ecdbc94) + calibration-results (c001749): `nfl-edge grade --season --week [--run]`; `output/grading_{season}.md` (CLV-zero header for backfilled seasons).
- test-e2e-grade (1f377ec): `tests/test_grade_e2e.py` (`db`).

### Checkpoint D — 2025 wk10 local Postgres; 2026 wk1 structured verdicts on Supabase
- Fresh local sim `30b9d16c-5f84-4105-a693-657a6ce95756` (5k draws): 14 games, invariants 196/196, warnings 4/28. Verdicts use the mean ("Houston is favored … by 5.9 points"); no moved-since-sim clause (one snapshot per game). `lines --recompute` on `a66ce78b-84cf-4285-afc1-622bfc459076` rewrote the 14 pre-0005 payloads.
- `nfl-edge grade --season 2025 --week 10`: 7 parquet runs, 588 `model.results` rows (7 × 84), 28 verdict rows, 0 unplayed, 0 missing parquet. `close_source = schedules` and `clv_points = 0` on every non-ML row (backfilled snapshots are post-kickoff).
- Picks (`is_last_snapshot and edge > 0`, 42 sides per run = 14 games × 3 markets). Newest run `30b9d16c`: **21-21-0**, flat ROI **+2.3%**, Kelly ROI +21.5%. Spread 7-7-0 (−5.2%), total 7-7-0 (−4.3%), moneyline 7-7-0 (+16.3% — plus-money dogs). The other six runs sit in 20-22-0 to 22-20-0, flat ROI −2.3% to +6.8%. ~50% as expected; overall ROI is not negative because the ML dogs paid more than the spread/total hold lost. Honest number, not a betting green light.
- Verdicts (only the two runs with chips: `30b9d16c` and `a66ce78b`): Side 7-7-0 ROI −5.2%, Total 7-7-0 ROI −4.3%, cover-call accuracy **57.1%** (n=14, coin flips excluded). The five older wk10 runs have edges but no verdict payloads.
- Calibration (all 7 runs, last snapshot, both sides of every market): Brier sim **0.2319** vs close **0.2365**; buckets 0.1–0.9 hit 0.00 / 0.13 / 0.34 / 0.48 / 0.52 / 0.66 / 0.87 / 1.00 (`monotone=True` on this week). Season file `output/grading_2025.md` uses the newest run only (same 21-21-0 / 57.1%).
- Supabase: 0005 applied; `nfl-edge lines --season 2026 --week 1 --recompute` rewrote 16 verdicts with `chips.*.market_type/side` and `calls.cover` (run `5823f735` still has null `mean_*` — median display until that week is re-simmed). No grading until games are played.
- First live grade: `nfl-edge grade --season 2026 --week 1` on Tue 2026-09-15; needs the `--lines-only` job running from now so pre-kickoff snapshots exist for CLV.

### How to read Checkpoint D (do not get excited)
- **Kelly ROI +21.5% on a 50% record is a one-week artifact.** Quarter-Kelly sizes plus-money dogs heavily; two or three of them hit and n is 14 moneyline picks. It will swing the other way on a different week. Watch **flat ROI** until there are ten graded weeks.
- **Brier 0.2319 vs close 0.2365** is the sim beating the market on one week by a hair. Same caveat. Season-wide 2025 was 0.225 vs 0.212 the other way.
- **CLV is zero everywhere** because backfilled snapshots are post-kickoff, as the plan stated. The first CLV that means anything comes from Week 1 pre-kickoff snapshots.

### `--lines-only` job (2026-09-06; replaced same day in Phase 0)
- Replaced by Checkpoint 0 above. Old 4h calendar plist is gone; `ops/` is the source of truth.

### grade-refine (trailing; not started)
- Per-game exposure cap across correlated markets; ROI by kickoff slot and by favorite/dog; player-prop and DFS grading when those views exist; `results` for the sim-time snapshot as well as the last (open-vs-close comparison of the model).

## Done
- Scaffold (d401be7): schedules ingest, migrations 0001–0002, configs, CLI shell
- docs/purpose.md, AGENTS.md, .cursor/rules
- env-migrate (7a5bd94): uv env, `nfl-edge db migrate|counts`, migration 0003, pytest `network` marker
- ingest-players (a7d7ada): raw.players crosswalk (24,832 players; 22,662 pfr, 4,720 fantasypros ids)
- ingest-stats (dc36d3a): player/team weekly stats (jsonb), pbp -> raw.team_game_agg; attempts/carries tie out exactly to nflverse team_stats on 2024
- ingest-opp-consensus-context (ea133c4): ffopportunity, FantasyPros weekly ECR backfill, depth charts (2024 and 2025 shapes), snap counts, rosters; COPY-based writes
- backfill (e5a8db0): `nfl-edge backfill 2020 2025` runs all modules in 41s; one market_lines snapshot per game (1693 = Σ games)
- priors-simple: team/usage/efficiency v1 (lookback + shrink only). Checkpoint B at 2025 wk10: league drives 10.83, plays/drive 5.71, PPD 2.135, FG/drive 0.158, neutral pass 0.588; team spread PPD 1.55–2.73; all four share types sum to 1.0 on every team; 32/32 teams have one QB1; 432 active players with history (61 QB / 110 RB / 163 WR / 98 TE). Players with no history are excluded until priors-refine adds a depth-chart cold start.
- tests-sim (2b96e83): 33 spec tests written before the simulator; all failed against stubs.
- sim-game (e54293a): drives-first game sim, fixed FG rate with solved p_td, game-script pass mix, OT resolution. Team-level dispersion at 5k: plays sd 7.9, margin sd 14.5, total sd 14.6, ties 0.4%.
- sim-players-scoring (b226846): Dirichlet/multinomial allocation off team draws, capped TD splits (Σ player TDs == team TDs in every draw), QB line == receiver sums, DK/FD/PPR/DST scoring.
- sim-slate (f1c6067): `nfl-edge sim --season S --week W --draws N`; parquet draws under data/draws/, model.sim_runs/proj_games/proj_players/player_correlations/sim_checks. 14 games at 5k draws in ~4s.
- backtest: `nfl-edge backtest --season 2025 --weeks 1-18 --draws 5000` -> output/backtest_2025.md (+ CSVs; gitignored). Results below.

## Backtest 2025 (v1 priors, 5k draws, 272 games, ~60s)
- PASS spread MAE 2.73 vs close (bias −0.12, corr 0.82); PASS total MAE 2.32 (bias +0.48, corr 0.76); PASS invariants 3808/3808.
- FAIL calibration monotone: P(home cover at close) buckets 0.3–0.7 hit 0.45 / 0.53 / 0.45 / 0.48. Flat at ~50% = the v1 sim has no information beyond the closing line. Sim-vs-result MAE 10.36 vs closing-line 9.72; Brier(home win) sim 0.225 vs spread-implied 0.212. Expected for lookback-only priors; not tuned away.
- Market-gap warnings 65/544 (58 spread, 7 total). Worst weeks: 18 (spread MAE 5.0, bias −2.8; resting starters), 17 (3.75), 15 (3.62). All QB-channel / overrides territory → priors-refine.
- Player baseline (mean weekly Spearman vs actual PPR, players ranked by both): QB sim 0.667 vs ECR 0.759; RB 0.741 vs 0.794; WR 0.640 vs 0.699; TE 0.624 vs 0.709. Sim trails consensus by 0.05–0.09 everywhere; gap is injury/QB information ECR has and v1 doesn't.
- Leakage audit clean: priors source never references schedules/outcomes; loaded history max week is W−1 for weeks 1/10/18; roster status at week ≤ W is the one pre-kickoff information assumption (a live run has the same).

## Backtest 2025 after priors-refine (same 5k draws, 272 games, ~68s)
- priors-refine: `priors/qb.py` (starter from `schedules.*_qb_id` → `qb_pass_factor` on off_ppd and receiver yardage, `qb_att_share` split to QB2 with exact passer sums), `priors/depth.py` (both depth-chart shapes → pre-kickoff rank; 2025 daily snapshots normalized in the loader, raw rows untouched), usage overrides (`raw.player_overrides` out/doubtful → 0, multiplier), depth-chart cold start, RZ shares shrunk toward own volume share.
- Spread MAE 2.73 → 2.60 (corr 0.82 → 0.84); total MAE 2.32 → 2.26; warnings 65 → 60; invariants 3808/3808.
- QB ranking: Spearman 0.667 → 0.754, now within 0.01 of ECR (0.763). RB/WR/TE unchanged (−0.05 / −0.06 / −0.09 vs ECR): the remaining gap is injury/inactive information (overrides table is empty in the backtest).
- Week 18 still the outlier (4.75; was 5.0): resting non-QB starters is not in any source we ingest.
- Calibration still flat vs the closing line (0.49 / 0.54 / 0.44 / 0.48 across the 0.3–0.7 buckets): no edge over close from public priors. This is the expected v1 outcome, not a defect; the acceptance criterion as written cannot be met without information the market lacks.
- Leakage audit clean; priors' only `raw.schedules` reads are week-W starters and gamedays (listed by the audit).

## Checkpoint A output (local Postgres 16, 2025-09-04)
Rows per season (2020 / 2021 / 2022 / 2023 / 2024 / 2025):
- schedules 269 / 285 / 284 / 285 / 285 / 285; market_lines 1693 total (one per game)
- team_game_agg + team_stats_weekly 538 / 570 / 568 / 570 / 570 / 570
- player_stats_weekly 17,581 / 18,947 / 18,809 / 18,621 / 18,961 / 19,400
- ff_opportunity_weekly 5,441 / 5,688 / 5,624 / 5,643 / 5,586 / 5,631
- ff_rankings_weekly 7,437 / 8,353 / 8,063 / 7,802 / 6,595 / 8,060 — weeks covered: 2020 wk1–16, 2021 wk1–17, 2022/2023/2025 wk2–17, 2024 wk4–17
- snap_counts ~25–27k per season; rosters_weekly ~44–47k; depth_charts ~37k (2020–2024), 554,215 daily-snapshot rows for 2025 (week null until priors-refine)
- players 24,832
- Crosswalk: snap_counts pfr ids unresolved via raw.players 0.05–0.32% per season; 0.00–0.12% of offensive snaps

## Blocked / needs a decision
- Nothing blocked. Supabase is live and matches the local Postgres 16 container (`docker run --name nfl-edge-pg -p 5433:5432 postgres:16`) row for row; keep the local container for the `db`-marked e2e test, whose 2025 wk10 draws exist only locally.

## Checkpoints
- [x] 0 — LaunchAgent 30 min (next fire ~13:03:57 MST 2026-09-06); overrides two-row fixture loaded then deleted
- [x] UI — Edge board live on a Vercel URL reading Week 1 from Supabase (architecture §8 step 4b; plan: web app). Preview https://nfl-edge-dj28g8tlj-transit-trends.vercel.app run `5823f735`.
- [x] A — backfill 2020–2025 loaded, `nfl-edge db counts` printed (local Postgres 2026-09-04; Supabase identical, same day)
- [x] B — `nfl-edge priors --season 2025 --week 10` plausible (see above)
- [x] Backtest 2025 report at 5k draws; invariants 100%; spread MAE 2.60 ≤ 3, total MAE 2.26 ≤ 4
- [x] C — `nfl-edge lines --season 2026 --week 1` prints 16 verdicts from a 20k run and `model.verdicts` holds 16 rows, on Supabase (run `5823f735`) and on local Postgres (run `3d4fe1c7`).
- [x] D — `nfl-edge grade --season 2025 --week 10` on local Postgres: 7 runs, 588 `model.results` rows, picks ~50%, CLV 0 by construction; 2026 wk1 verdicts on Supabase carry structured chip/call fields. First live grade Tue 2026-09-15.
- [x] 2 — 150 Week 1 DK Main lineups + upload CSV; `/lineups` and `/games` on preview https://nfl-edge-902bjznuh-transit-trends.vercel.app (run `e7a5ff4e`).
- [x] 3 — two Week 1 props on `/props`; TNF showdown lineups on run `bf9a11f4` `/week/1/dfs/dk/showdown` (local + preview https://nfl-edge-56byuj1hm-transit-trends.vercel.app). Third prop row never entered. Phase 4 waits for Tue 2026-09-15 live grade.
- Cover-calibration monotonicity vs the close is retired as a build gate (decision, 2026-09-04): a public-data model is not expected to beat the closing line at build time. It is a season-long grading target (Checkpoint D: Brier sim 0.2319 vs close 0.2365 on 2025 wk10). Honest baseline every refinement must beat: sim-vs-result MAE 10.31 against the close's 9.72.

## props-refine (2026-09-07)
- Prior-season week 18 is excluded in `history_where` / `drop_prior_week18`. Usage/efficiency shrink with unweighted `n_eff`; team channel keeps recency-weighted `sum(w)`. Live Week 1 run `bf9a11f4` already used this; do not rebuild until after Tue 2026-09-15 grade.
- Announced starters: `schedules.home_qb_id` / `away_qb_id` still 0/16 for 2026 week 1. Re-ingest Wed 2026-09-09 (TNF) and Sat so the QB channel picks them up. No ingest today.
- Depth-chart cold start now ranks 1–5 (`0.20` / `0.12` at 4/5). Rank 6+ with no history still excluded. Takes effect on the next sim, not the live run.

## Open items for the next plan (lines/edge, DFS export)
- Populate `raw.player_overrides` weekly via `nfl-edge overrides` and DK Status on salary ingest — 156 Week 1 rows from the DK Main CSV (101 out, 55 Q); leftover unmatched names stay in `output/dk_salaries_*.txt`.
- Depth-chart cold start ranks 6+ with no history are still excluded.
- OT is a one-drive resolution (0.4% ties); margin/total sd run ~0.5–1 point wide of NFL history — revisit once P(cover) is graded against real bets.
- Supabase `statement_timeout` is 2 minutes for the `postgres` role. Any future query over `raw.depth_charts` daily rows (1.24M and growing ~3k/day) should filter on `(season, week, club_code)` (the only index) or add an index on `(season, dt)` in the next migration.
