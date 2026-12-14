-- 0057: Index daily (2025+) depth-chart snapshots by (season, dt desc) where week is null.
-- Serves both web/src/lib/queries/elevated.ts and src/nfl_edge/priors/depth.py so finding the
-- latest snapshot on/before a week's first gameday and reading that snapshot use index seeks
-- instead of scanning ~1.6M historical rows twice.

create index if not exists depth_charts_season_dt_idx
  on raw.depth_charts (season, dt desc)
  where week is null;
