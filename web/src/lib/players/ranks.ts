import { normalizePosition } from "@/components/ui/PositionPill";
import { computeRowHolisticScore } from "@/lib/holistic-score";
import type { WeekPlayer } from "@/lib/types";

/** Rank 1 = highest non-null metric among rows sharing a real position. */
export function positionRanks<T>(
  rows: T[],
  getPos: (row: T) => string | null | undefined,
  getVal: (row: T) => number | null | undefined,
): (number | null)[] {
  const out: (number | null)[] = rows.map(() => null);
  const buckets = new Map<string, { i: number; val: number }[]>();
  rows.forEach((row, i) => {
    const pos = normalizePosition(getPos(row));
    const val = getVal(row);
    if (!pos || val == null || !Number.isFinite(val)) return;
    const list = buckets.get(pos) ?? [];
    list.push({ i, val });
    buckets.set(pos, list);
  });
  for (const list of buckets.values()) {
    list.sort((a, b) => b.val - a.val);
    list.forEach((row, rank) => {
      out[row.i] = rank + 1;
    });
  }
  return out;
}

/**
 * Percentile (0..1, 1.0 = best in position) among rows sharing a real position.
 * Returns null for rows with null/non-finite values.
 */
export function positionPercentiles<T>(
  rows: T[],
  getPos: (row: T) => string | null | undefined,
  getVal: (row: T) => number | null | undefined,
): (number | null)[] {
  const out: (number | null)[] = rows.map(() => null);
  const buckets = new Map<string, { i: number; val: number }[]>();
  rows.forEach((row, i) => {
    const pos = normalizePosition(getPos(row));
    const val = getVal(row);
    if (!pos || val == null || !Number.isFinite(val)) return;
    const list = buckets.get(pos) ?? [];
    list.push({ i, val });
    buckets.set(pos, list);
  });
  for (const list of buckets.values()) {
    list.sort((a, b) => b.val - a.val);
    const n = list.length;
    list.forEach((row, rank) => {
      out[row.i] = n <= 1 ? 1 : 1 - rank / (n - 1);
    });
  }
  return out;
}


export type PlayerRank = {
  proj: number | null;
  projPct: number | null;
  valPct: number | null;
  floorPct: number | null;
  ceilPct: number | null;
  holistic: ReturnType<typeof computeRowHolisticScore>;
};

/** Position rank, percentiles and holistic score per player, keyed by DK id (else gsis id). */
export function playerRanks(players: WeekPlayer[]): Record<string, PlayerRank> {
  const proj = positionRanks(players, (p) => p.position, (p) => p.fpts_dk_mean);
  const projPct = positionPercentiles(players, (p) => p.position, (p) => p.fpts_dk_mean);
  const valPct = positionPercentiles(players, (p) => p.position, (p) => p.value);
  const floorPct = positionPercentiles(players, (p) => p.position, (p) => p.floor);
  const ceilPct = positionPercentiles(players, (p) => p.position, (p) => p.ceiling);
  const out: Record<string, PlayerRank> = {};
  players.forEach((p, i) => {
    const pcts = {
      projPct: projPct[i] ?? null,
      valPct: valPct[i] ?? null,
      floorPct: floorPct[i] ?? null,
      ceilPct: ceilPct[i] ?? null,
    };
    out[p.player_dk_id ?? p.player_id] = {
      proj: proj[i] ?? null,
      ...pcts,
      holistic: computeRowHolisticScore(p, pcts),
    };
  });
  return out;
}
