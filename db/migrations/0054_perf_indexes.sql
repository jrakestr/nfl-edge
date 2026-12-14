-- 0054: Lookup indexes for the web app's hot paths.
-- sim_runs: runsForWeek / newestWeek / slateLineupAudit filter on (season, week) and sort by created_at.
-- market_lines: market_lines_latest picks the newest row per (game_id, source, bookmaker).
-- fantasypros_snapshots: league roster/acquire take the newest rankings row per player across weeks.

create index if not exists sim_runs_season_week_created_idx
  on model.sim_runs (season, week, created_at desc);

create index if not exists market_lines_game_source_captured_idx
  on raw.market_lines (game_id, source, bookmaker, captured_at desc, id desc);

create index if not exists fantasypros_snapshots_player_fetched_idx
  on raw.fantasypros_snapshots (endpoint, season, player_id, fetched_at desc)
  where player_id is not null;
