-- EdgeStack coordination. Additive only: new ops tables and one view over existing raw
-- timestamps. The Python CLI is the only writer. Nothing in sim/ or priors/ reads this.

create schema if not exists ops;

-- One row per unit of agent work. Claim with the SKIP LOCKED update in workspace.py.
-- A lease lasts 10 minutes; an expired claim can be taken by the next worker.
create table if not exists ops.agent_tasks (
  id uuid primary key default gen_random_uuid(),
  run_id uuid not null,
  intent text not null,
  scope jsonb not null default '{}',
  status text not null default 'pending'
    check (status in ('pending', 'claimed', 'done', 'failed', 'blocked')),
  owner_agent text,
  lease_expires_at timestamptz,
  created_at timestamptz not null default now(),
  completed_at timestamptz
);
create index if not exists agent_tasks_claim_idx
  on ops.agent_tasks (status, created_at);

-- Append-only conclusions. A flip inserts a row; it does not edit an earlier one.
create table if not exists ops.event_log (
  id bigserial primary key,
  run_id uuid,
  season int,
  week int,
  game_id text,
  player_id text,
  debate_id uuid,
  actor text not null,
  type text not null,
  before jsonb,
  after jsonb,
  reason text,
  dataset_refs jsonb not null default '[]',
  created_at timestamptz not null default now()
);
create index if not exists event_log_week_idx
  on ops.event_log (season, week, created_at desc);

-- Typed claims inside a bounded debate. round is 1..3.
create table if not exists ops.debate_messages (
  id bigserial primary key,
  debate_id uuid not null,
  agent text not null,
  claim_type text not null check (claim_type in ('fact', 'projection', 'opinion')),
  content text not null,
  basis jsonb not null default '[]',
  confidence double precision,
  round int not null check (round between 1 and 3),
  created_at timestamptz not null default now()
);
create index if not exists debate_messages_debate_idx
  on ops.debate_messages (debate_id, round, id);

-- The daily card: one row per bet or lineup. New versions insert and point
-- supersedes_id at the previous row. Payload is frozen by the trigger below.
-- Graded columns are the only fields a later grade run may fill in.
create table if not exists ops.agent_card (
  id uuid primary key default gen_random_uuid(),
  season int not null,
  week int not null,
  kind text not null check (kind in ('bet', 'lineup')),
  status text not null
    check (status in ('draft', 'published', 'withheld', 'superseded', 'needs_human')),
  supersedes_id uuid references ops.agent_card (id),
  run_id uuid,
  orchestration_run_id uuid,
  slate text,
  game_id text,
  ref_key text not null,
  payload jsonb not null,
  basis jsonb not null default '{}',
  confidence double precision,
  reason text,
  owner_agent text not null default 'orchestrator',
  outcome int,
  pnl numeric,
  clv_points numeric,
  actual_fpts numeric,
  graded_at timestamptz,
  created_at timestamptz not null default now()
);
create index if not exists agent_card_week_idx
  on ops.agent_card (season, week, created_at desc);
create unique index if not exists agent_card_live_ref_idx
  on ops.agent_card (season, week, ref_key)
  where status in ('published', 'withheld', 'needs_human', 'draft');

create or replace function ops.reject_agent_card_payload_update()
returns trigger
language plpgsql
as $$
begin
  if new.payload is distinct from old.payload
     or new.basis is distinct from old.basis
     or new.kind is distinct from old.kind
     or new.season is distinct from old.season
     or new.week is distinct from old.week
     or new.ref_key is distinct from old.ref_key
     or new.run_id is distinct from old.run_id
     or new.owner_agent is distinct from old.owner_agent then
    raise exception 'agent_card payload is append-only; insert a new version';
  end if;
  return new;
end
$$;

drop trigger if exists agent_card_append_only on ops.agent_card;
create trigger agent_card_append_only
  before update on ops.agent_card
  for each row execute function ops.reject_agent_card_payload_update();

-- Latest pull time per input kind. Age is computed at read time.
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
         -- The injury pull only. player_overrides.updated_at also moves on a usage
         -- edit or a status saved for another week, which would hide a stale pull.
         (select max(fetched_at)
          from raw.fantasypros_snapshots
          where endpoint = 'injuries')
  union all
  select 'depth_chart',
         (select max(coalesce(dt, ingested_at)) from raw.depth_charts)
  union all
  select 'salaries',
         (select max(ingested_at) from raw.dk_salaries)
) stamps;

do $$
begin
  if exists (select 1 from pg_roles where rolname = 'web_reader') then
    grant usage on schema ops to web_reader;
    grant select on all tables in schema ops to web_reader;
    grant select on ops.data_freshness to web_reader;
    alter default privileges in schema ops grant select on tables to web_reader;
    revoke create on schema ops from web_reader;
  end if;
end
$$;
