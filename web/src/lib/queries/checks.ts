import { cached, RUN_TTL, runTag } from "@/lib/cache";
import { sql } from "@/lib/db";
import { GameChecksSchema, type CheckStatusValue, type FailedCheck, type GameChecks } from "@/lib/types";

export {
  atRunLabel,
  formatFailedGame,
  formatFailedLine,
  formatGapCaption,
  groupFailedChecks,
  marketGapCaptions,
  type FailedCheckGroup,
  type FailedCheckItem,
} from "@/lib/check-display";

export type RawCheck = {
  game_id: string | null;
  check_name: string;
  severity: string; // 'invariant' | 'warning'
  passed: boolean;
  value: number | null;
  threshold: number | null;
  team: string | null;
};

function numOrNull(v: unknown): number | null {
  if (v == null || v === "") return null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}

export function toFailedRow(r: RawCheck): FailedCheck {
  return {
    check_name: r.check_name,
    value: numOrNull(r.value),
    threshold: numOrNull(r.threshold),
    team: r.team ?? null,
    severity: r.severity,
  };
}

/** Same rule as outputs/lines.py::game_status: any failed invariant → fail; any failed warning → warn. */
export function statusFor(rows: RawCheck[]): {
  status: CheckStatusValue;
  failed: string[];
  failedRows: FailedCheck[];
} {
  const failedRaw = rows.filter((r) => !r.passed);
  const inv = failedRaw.filter((r) => r.severity === "invariant");
  const warn = failedRaw.filter((r) => r.severity !== "invariant");
  const ordered = [...inv, ...warn];
  const failed = [...new Set(ordered.map((r) => r.check_name))];
  const failedRows = ordered.map(toFailedRow);
  if (inv.length) return { status: "fail", failed, failedRows };
  if (warn.length) return { status: "warn", failed, failedRows };
  return { status: "ok", failed, failedRows };
}

/** Per-game check status for a run, keyed by game_id. Games with no check rows are `ok`. */
export async function checksForRun(runId: string): Promise<Map<string, GameChecks>> {
  const hit = await cached(["checksForRun:v2", runId], () => checksList(runId), {
    tags: [runTag(runId)],
    revalidate: RUN_TTL,
  });
  const list = hit == null ? [] : Array.isArray(hit) ? hit : ((await checksList(runId)) ?? []);
  return new Map(list.map((c) => [c.game_id, c]));
}

async function checksList(runId: string): Promise<GameChecks[] | null> {
  const rows = (await sql()`
    select game_id, check_name, severity, passed,
           value::float8 as value, threshold::float8 as threshold, team
    from model.sim_checks
    where run_id = ${runId}::uuid and game_id is not null`) as unknown as RawCheck[];
  const byGame = new Map<string, RawCheck[]>();
  for (const r of rows) {
    if (!r.game_id) continue;
    const list = byGame.get(r.game_id) ?? [];
    list.push(r);
    byGame.set(r.game_id, list);
  }
  const out: GameChecks[] = [];
  for (const [game_id, list] of byGame) {
    const { status, failed, failedRows } = statusFor(list);
    out.push(
      GameChecksSchema.parse({
        game_id,
        status,
        failed,
        failedRows,
        invariants: list.filter((r) => r.severity === "invariant").length,
        warnings: list.filter((r) => r.severity !== "invariant").length,
      }),
    );
  }
  return out.length ? out : null;
}

/** Run-level roll-up for the RunBadge / header dot. */
export function runStatus(checks: Map<string, GameChecks>): CheckStatusValue {
  let s: CheckStatusValue = "ok";
  for (const c of checks.values()) {
    if (c.status === "fail") return "fail";
    if (c.status === "warn") s = "warn";
  }
  return s;
}
