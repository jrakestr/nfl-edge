import { unstable_cache } from "next/cache";

const MISSING_CACHE = "Invariant: incrementalCache missing";

class EmptyResult extends Error {}

/**
 * Next data cache around one query. The result must be JSON-safe (no Date, Map, Set).
 * Null is never stored, so a missing build or a failed fetch is retried on the next request.
 * Outside a Next request (scripts, tests) the query runs uncached.
 */
export async function cached<T>(
  key: (string | number)[],
  fn: () => Promise<T | null>,
  opts: { tags: string[]; revalidate: number },
): Promise<T | null> {
  const run = unstable_cache(
    async () => {
      const v = await fn();
      if (v == null) throw new EmptyResult();
      return v;
    },
    key.map(String),
    opts,
  );
  try {
    return await run();
  } catch (e) {
    if (e instanceof EmptyResult) return null;
    if (e instanceof Error && e.message.startsWith(MISSING_CACHE)) return fn();
    throw e;
  }
}

/** Sim outputs never change once a run is written. */
export const RUN_TTL = 3600;
/** Latest lines can move. A repeat view is allowed to be a minute behind. */
export const LINE_TTL = 60;
export const runTag = (runId: string) => `run:${runId}`;
export const weekTag = (season: number, week: number) => `week:${season}-${week}`;
