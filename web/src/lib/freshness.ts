/** Display rules for input age. Mirrors src/nfl_edge/agents/freshness.py. SQL-free. */

export const FRESHNESS_LIMITS = {
  injuries: { gameDay: 15, off: 6 * 60 },
  odds: { gameDay: 10, off: 60 },
  depth_chart: { gameDay: 2 * 60, off: 24 * 60 },
  salaries: { gameDay: 2 * 60, off: 24 * 60 },
} as const;

export type FreshnessKind = keyof typeof FRESHNESS_LIMITS;
export type FreshnessTone = "fresh" | "warn" | "stale";

export function limitMinutes(kind: string, gameDay: boolean): number | null {
  const rule = FRESHNESS_LIMITS[kind as FreshnessKind];
  if (!rule) return null;
  return gameDay ? rule.gameDay : rule.off;
}

/** Exactly at the limit is still fresh. Missing age is stale. */
export function freshnessTone(ageMin: number | null, limitMin: number | null): FreshnessTone {
  if (ageMin == null || limitMin == null || Number.isNaN(ageMin)) return "stale";
  if (ageMin > limitMin) return "stale";
  if (ageMin < limitMin && ageMin > limitMin * 0.75) return "warn";
  return "fresh";
}

export function ageLabel(ageMin: number | null): string {
  if (ageMin == null || Number.isNaN(ageMin)) return "missing";
  return `${Math.round(ageMin)}m`;
}

export function staleKinds(
  rows: { kind: string; ageMin: number | null }[],
  gameDay: boolean,
): string[] {
  return rows
    .filter((row) => freshnessTone(row.ageMin, limitMinutes(row.kind, gameDay)) === "stale")
    .map((row) => row.kind);
}
