import { z } from "zod";
import { GATED_KINDS, limitMinutes } from "./freshness";
import type { CardItem, FreshnessSnapshot } from "./queries/coordination";
import { mapTeam, parseGameInfo } from "./slate";

export function blockedInputs(snapshot: FreshnessSnapshot): string[] {
  if (snapshot.missing) return ["freshness view"];
  return GATED_KINDS.filter((kind) => {
    const matches = snapshot.rows.filter((row) => row.kind === kind);
    const row = matches[0];
    return matches.length !== 1 || !row?.fetchedAt || !Number.isFinite(Date.parse(row.fetchedAt))
      || row.ageMin == null || !Number.isFinite(row.ageMin) || row.ageMin < 0
      || row.ageMin > limitMinutes(kind, snapshot.gameDay)!;
  });
}

export type CardGate = { runId: string | null; blocked: string[]; now: number };

export function cardBlock(item: CardItem, gate: CardGate): string | null {
  if (gate.blocked.length) return "Stale inputs";
  if (!gate.runId || gate.runId !== item.runId) return "Not the current complete sim";
  if (item.outcome != null || item.pnl != null || item.actualFpts != null) return "Graded";
  if (item.quoteChanged) return "Quote changed. Regenerate the card.";
  const kickoff = item.payload.kickoff;
  if (typeof kickoff !== "string" || !Number.isFinite(Date.parse(kickoff))) return "Missing kickoff";
  return Date.parse(kickoff) <= gate.now ? "Kickoff passed" : null;
}

const slots = ["QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "DST"];
const roster = z.object({
  dk_ids: z.array(z.string().regex(/^\d+$/)).length(9),
  names: z.array(z.string().trim().min(1)).length(9),
  slots: z.array(z.string()).length(9),
  salary_used: z.int().positive().max(50_000),
  proj_fpts: z.number(),
});

export type CardSalary = {
  dkId: string;
  playerId: string | null;
  name: string;
  position: string;
  salary: number;
  team: string;
  gameInfo: string | null;
  status: string | null;
};

export type CardUpload = { csv: string; orchestrationId: string } | { reason: string };

/** Main is the sole slate produced by agent run. Audit the entire published cut or refuse it. */
export function cardUpload(items: CardItem[], gate: CardGate, salaries: CardSalary[], slateId: string): CardUpload {
  const cut = items.filter((item) => item.kind === "lineup" && item.status === "published");
  const orchestrationId = cut[0]?.orchestrationId;
  if (!orchestrationId) return { reason: "No published lineup run." };
  const slate = new Map(salaries.map((row) => [row.dkId, row]));
  if (!slate.size || slate.size !== salaries.length) return { reason: "Missing or ambiguous Main salaries." };
  const lines = [slots.join(",")];
  for (const item of cut) {
    const block = cardBlock(item, gate);
    if (block) return { reason: block };
    if (item.orchestrationId !== orchestrationId || item.slate !== slateId) {
      return { reason: "Mixed card runs or unsupported slate." };
    }
    const parsed = roster.safeParse(item.payload);
    if (!parsed.success) return { reason: "Incomplete roster or salary outside the cap." };
    const { dk_ids, names, slots: actual, salary_used } = parsed.data;
    const players = new Set<string>();
    const games = new Set<string>();
    let salary = 0;
    for (const [i, id] of dk_ids.entries()) {
      const slot = slots[i];
      const row = slate.get(id);
      const game = parseGameInfo(row?.gameInfo);
      if (row?.status && ["ir", "out", "doubtful"].includes(row.status.toLowerCase())) {
        return { reason: `${row.name} is unavailable. Regenerate the card.` };
      }
      if (!row || !game || !row.team || ![game.away, game.home].includes(mapTeam(row.team))
        || row.name !== names[i] || !Number.isInteger(row.salary) || row.salary <= 0
        || actual[i].replace(/\d+$/, "") !== slot
        || (slot === "FLEX" ? !["RB", "WR", "TE"].includes(row.position) : slot !== row.position)) {
        return { reason: "Roster does not match Main positions, games or salaries." };
      }
      players.add(row.playerId || `${row.name}|${row.team}`);
      games.add(`${game.away}@${game.home}`);
      salary += row.salary;
    }
    if (players.size !== 9 || games.size < 2 || salary !== salary_used) {
      return { reason: "Duplicate player, fewer than two games or mismatched salary." };
    }
    // Numeric slate IDs only: neither names nor untrusted text can enter the CSV.
    lines.push(dk_ids.join(","));
  }
  return { csv: lines.join("\r\n") + "\r\n", orchestrationId };
}
