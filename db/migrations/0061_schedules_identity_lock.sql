-- game_id, teams, and stadium identify the stored schedule row. Kickoff may flex.
create or replace function raw.schedules_lock_identity()
returns trigger
language plpgsql
as $$
begin
  if new.game_id is distinct from old.game_id
     or new.home_team is distinct from old.home_team
     or new.away_team is distinct from old.away_team
     or new.stadium is distinct from old.stadium then
    raise exception 'raw.schedules identity columns cannot be overwritten';
  end if;
  return new;
end
$$;

drop trigger if exists schedules_lock_identity on raw.schedules;
create trigger schedules_lock_identity
  before update on raw.schedules
  for each row execute function raw.schedules_lock_identity();
