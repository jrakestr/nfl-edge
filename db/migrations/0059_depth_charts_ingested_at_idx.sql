-- ops.data_freshness now takes max(ingested_at) for the depth chart.
-- The older coalesce(dt, ingested_at) index cannot answer that aggregate.
create index if not exists depth_charts_ingested_at_idx
  on raw.depth_charts (ingested_at);
