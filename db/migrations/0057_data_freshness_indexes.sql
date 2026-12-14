-- ops.data_freshness takes max() over these stamps. Without a leading timestamp
-- index each max walks the table, and the view exceeds web_reader's 15s timeout.

create index if not exists market_lines_captured_at_idx
  on raw.market_lines (captured_at);

create index if not exists fantasypros_snapshots_endpoint_fetched_idx
  on raw.fantasypros_snapshots (endpoint, fetched_at desc);

create index if not exists depth_charts_freshness_idx
  on raw.depth_charts ((coalesce(dt, ingested_at)));

create index if not exists dk_salaries_ingested_at_idx
  on raw.dk_salaries (ingested_at);
