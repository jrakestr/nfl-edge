-- League-wide graded-miss factors the sim applied on this run.
-- 1 means no correction. Written with the rest of run_team_inputs.

alter table model.run_team_inputs
  add column if not exists qb_grade_factor numeric,
  add column if not exists total_grade_factor numeric;
