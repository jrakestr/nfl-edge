export type ScoreFields = {
  home_score: number | null;
  away_score: number | null;
  result: number | null;
  is_final: boolean;
};

export type EspnScore = {
  state: string;
  home_score: number | null;
  away_score: number | null;
};

/**
 * Official schedule score stays once it is final.
 * Until then, a live or final ESPN score fills the row.
 * Margin is home minus away, the same sign as the schedule result.
 */
export function withEspnScore<T extends ScoreFields>(row: T, espn: EspnScore | null): T {
  if (row.is_final && row.home_score != null && row.away_score != null && row.result != null) {
    return row;
  }
  if (!espn || (espn.state !== "final" && espn.state !== "live")) return row;
  if (espn.home_score == null || espn.away_score == null) return row;
  const final = espn.state === "final";
  return {
    ...row,
    home_score: espn.home_score,
    away_score: espn.away_score,
    result: final ? espn.home_score - espn.away_score : row.result,
    is_final: final,
  };
}
