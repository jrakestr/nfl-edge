-- 0056: Record whether the pre-kickoff sim run already baked Elo into mean_spread
-- so plan_week never double-counts (r_home - r_away) on live runs.

alter table model.elo_updates
  add column if not exists run_had_elo boolean not null default false;
