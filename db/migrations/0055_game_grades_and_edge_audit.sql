-- 0055: Per-game divergence grades and edge/fade calibration audit with 95% confidence intervals.
-- Populated by results/game_grades.py from results/grade.py (post-game) and `nfl-edge edge-audit`.

create table if not exists model.game_grades (
  game_id text primary key,
  run_id uuid not null references model.sim_runs(run_id) on delete cascade,
  season int not null,
  week int not null,
  home_team text not null,
  away_team text not null,
  sim_spread double precision not null,
  market_spread double precision,
  actual_margin double precision not null,
  sim_total double precision not null,
  market_total double precision,
  actual_total double precision not null,
  spread_gap double precision,
  total_gap double precision,
  spread_err double precision not null,
  total_err double precision not null,
  market_spread_err double precision,
  market_total_err double precision,
  max_edge_pct double precision,
  graded_at timestamptz not null default now()
);

create index if not exists game_grades_season_week_idx
  on model.game_grades (season, week, game_id);

create table if not exists model.edge_calibration_audit (
  season int not null,
  edge_bucket text not null,
  market_type text not null,
  price_band text not null,
  n int not null,
  wins int not null,
  losses int not null,
  hit_rate double precision,
  hit_ci_lo double precision,
  hit_ci_hi double precision,
  sim_roi double precision,
  sim_roi_ci_lo double precision,
  sim_roi_ci_hi double precision,
  fade_wins int not null,
  fade_losses int not null,
  fade_roi double precision,
  fade_roi_ci_lo double precision,
  fade_roi_ci_hi double precision,
  significant boolean not null default false,
  weeks_included int not null,
  computed_at timestamptz not null default now(),
  primary key (season, edge_bucket, market_type, price_band)
);

do $$
begin
  if exists (select 1 from pg_roles where rolname = 'web_reader') then
    grant select on model.game_grades to web_reader;
    grant select on model.edge_calibration_audit to web_reader;
  end if;
end
$$;
