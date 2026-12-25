-- Freshness is the last successful pull, not nflverse's own chart timestamp.
-- A re-check of an unchanged depth chart must clear the stale banner.
create or replace view ops.data_freshness as
select kind,
       fetched_at,
       case
         when fetched_at is null then null
         else extract(epoch from (now() - fetched_at)) / 60.0
       end as age_min
from (
  select 'odds'::text as kind,
         (select max(captured_at) from raw.market_lines) as fetched_at
  union all
  select 'injuries',
         (select max(fetched_at)
          from raw.fantasypros_snapshots
          where endpoint = 'injuries')
  union all
  select 'depth_chart',
         (select max(ingested_at) from raw.depth_charts)
  union all
  select 'salaries',
         (select max(ingested_at) from raw.dk_salaries)
) stamps;
