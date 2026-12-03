import { sql } from "@/lib/db";
import { toStripGame, type StripGame } from "@/lib/kickoff";
import { withEspnScore } from "@/lib/live-score";

function intOrNull(v: unknown): number | null {
  if (v == null || v === "") return null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? Math.trunc(n) : null;
}

/** Week slate chips. Official score once it is final; ESPN until then. */
export async function stripGames(season: number, week: number): Promise<StripGame[]> {
  const rows = await sql()`
    select s.game_id, s.home_team as home, s.away_team as away,
           to_char(s.gameday, 'YYYY-MM-DD') as gameday, s.gametime, s.location,
           s.home_score, s.away_score, s.result::float8 as result,
           (s.home_score is not null and s.away_score is not null and s.result is not null) as is_final,
           g.state as live_state, g.home_score as live_home, g.away_score as live_away
    from raw.schedules s
    left join raw.live_games g
      on g.season = s.season and g.week = s.week
     and g.home = s.home_team and g.away = s.away_team
     and g.state in ('live', 'final')
    where s.season = ${season} and s.week = ${week}
    order by s.gameday, s.gametime, s.game_id`;
  return rows.map((r) => {
    const state = r.live_state == null ? "" : String(r.live_state);
    const scored = withEspnScore(
      {
        home_score: intOrNull(r.home_score),
        away_score: intOrNull(r.away_score),
        result: r.result == null ? null : Number(r.result),
        is_final: Boolean(r.is_final),
      },
      state === "live" || state === "final"
        ? { state, home_score: intOrNull(r.live_home), away_score: intOrNull(r.live_away) }
        : null,
    );
    return toStripGame({
      game_id: String(r.game_id),
      home: String(r.home),
      away: String(r.away),
      gameday: String(r.gameday),
      gametime: (r.gametime as string | null) ?? null,
      location: (r.location as string | null) ?? null,
      away_score: scored.away_score,
      home_score: scored.home_score,
      is_final: scored.is_final,
    });
  });
}
