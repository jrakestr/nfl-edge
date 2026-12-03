import { isOptimizerV2Enabled } from "@/lib/config";
import {
  addUniqueness,
  classicConstraints,
  classicForcedInError,
  flexConstructionError,
  scriptExemptIds,
} from "./classic";
import { adjustedFpts, profile, type SlateKind } from "./construction";
import { isStanceHard, scriptAdjustedObjective } from "./game-script";
import { solveMip } from "./glpk";
import { sourceObjective } from "./points";
import { assertUniquePlayerIds, jitterProj, playerKey } from "./pool";
import { addShowdownUniqueness, showdownConstraints } from "./showdown";
import { assignClassic, assignShowdown, idsOf } from "./slots";
import { partnerId, type SlateCorr } from "./stack-suggestions";
import type { OptPlayer, SolveControls, SolvedLineup } from "./types";

export { scriptExemptIds };

export function playerObjective(
  p: OptPlayer,
  controls: SolveControls,
  kind: SlateKind,
  rng: () => number = () => 0,
  corrBonus = 0,
): number {
  const prof = profile(kind, controls.construction);
  const raw =
    controls.points !== "dk"
      ? sourceObjective(p.proj, p.proj_own, prof)
      : adjustedFpts(p.proj, p.p25, p.p90, p.proj_own, prof);
  let scripted = scriptAdjustedObjective(p, raw, controls, kind === "showdown");
  if (isOptimizerV2Enabled() && controls.leverageWeight && controls.leverageWeight > 0) {
    const ceilGap = Math.max(0, (p.p90 ?? p.proj) - p.proj);
    scripted += controls.leverageWeight * (0.5 * ceilGap - 15 * (p.proj_own ?? 0));
  }
  if (isOptimizerV2Enabled() && corrBonus !== 0) {
    scripted += corrBonus;
  }
  return jitterProj(scripted, controls.randomness, rng);
}

function wouldBreakHardScript(
  candidateId: string,
  players: OptPlayer[],
  controls: SolveControls,
  excludes: Set<string>,
): boolean {
  const stances = controls.gameScripts ?? [];
  for (const stance of stances) {
    if (!isStanceHard(stance, controls.scriptMode)) continue;
    const remaining = players.filter(
      (p) =>
        p.game_id === stance.gameId &&
        p.player_dk_id !== candidateId &&
        !excludes.has(p.player_dk_id),
    );
    if (stance.script === "shootout") {
      const hasQb = remaining.some(
        (p) => p.position === "QB" && (!stance.team || p.team === stance.team),
      );
      if (!hasQb) return true;
      const candidate = players.find((p) => p.player_dk_id === candidateId);
      if (candidate?.game_id === stance.gameId) {
        const minStack = Math.max(controls.stackN, 2);
        const minBring = Math.max(controls.bringBack, 1);
        const qbTeams = [
          ...new Set(
            remaining
              .filter((p) => p.position === "QB" && (!stance.team || p.team === stance.team))
              .map((p) => p.team),
          ),
        ];
        const stillViable = qbTeams.some((tm) => {
          const wrTe = remaining.filter(
            (p) => p.team === tm && (p.position === "WR" || p.position === "TE"),
          ).length;
          const bring = remaining.filter(
            (p) => p.team !== tm && p.position !== "QB" && p.position !== "DST",
          ).length;
          return wrTe >= minStack && bring >= minBring;
        });
        if (!stillViable) return true;
      }
    } else if (stance.script === "control") {
      const gp = players.filter((p) => p.game_id === stance.gameId);
      const leadTeam = stance.team || gp[0]?.team;
      const hasRb = remaining.some((p) => p.team === leadTeam && p.position === "RB");
      if (!hasRb) return true;
    }
  }
  return false;
}

function corrBonusByDkId(
  players: OptPlayer[],
  controls: SolveControls,
  pairs: SlateCorr[],
): Map<string, number> {
  const out = new Map<string, number>();
  const weight = controls.corrWeight ?? 0;
  if (!isOptimizerV2Enabled() || weight <= 0 || pairs.length === 0) return out;

  const anchorPlayerIds = new Set<string>();
  const byDk = new Map(players.map((p) => [p.player_dk_id, p]));
  for (const id of [...controls.locks, ...controls.stackIds]) {
    const pid = byDk.get(id)?.player_id;
    if (pid) anchorPlayerIds.add(pid);
  }
  for (const stance of controls.gameScripts ?? []) {
    if (stance.script !== "shootout") continue;
    const qbs = players
      .filter(
        (p) =>
          p.game_id === stance.gameId &&
          p.position === "QB" &&
          (!stance.team || p.team === stance.team) &&
          Boolean(p.player_id),
      )
      .sort((a, b) => b.proj - a.proj);
    if (qbs[0]?.player_id) anchorPlayerIds.add(qbs[0].player_id);
  }
  if (anchorPlayerIds.size === 0) return out;

  for (const p of players) {
    if (!p.player_id || anchorPlayerIds.has(p.player_id)) continue;
    let corrSum = 0;
    let corrCount = 0;
    for (const anchorPid of anchorPlayerIds) {
      for (const row of pairs) {
        const partner = partnerId(row, anchorPid);
        if (partner === p.player_id && row.corr_dk > 0) {
          corrSum += row.corr_dk;
          corrCount += 1;
        }
      }
    }
    if (corrCount === 0) continue;
    const avgCorr = corrSum / corrCount;
    const sd =
      p.p90 != null && p.p90 > p.proj
        ? (p.p90 - p.proj) / 1.2816
        : Math.max(1, p.proj * 0.25);
    out.set(p.player_dk_id, weight * avgCorr * sd);
  }
  return out;
}

function selected(vars: Record<string, number>, players: OptPlayer[], prefix = "x"): OptPlayer[] {
  return players.filter((_, i) => (vars[`${prefix}${i}`] ?? 0) > 0.5);
}

function requiredIds(players: OptPlayer[], controls: SolveControls, showdown: boolean): Set<string> {
  const inPool = new Set(players.map((p) => p.player_dk_id));
  const required = new Set(controls.locks.filter((id) => inPool.has(id)));
  if (!showdown && controls.requireStack) {
    const stack = controls.stackIds.filter((id) => inPool.has(id));
    if (stack.length >= 2) {
      for (const id of stack) required.add(id);
    }
  }
  return required;
}

function assertLineupPlayerIds(picked: OptPlayer[]): void {
  const seen = new Map<string, OptPlayer>();
  for (const p of picked) {
    const id = playerKey(p);
    const prev = seen.get(id);
    if (prev) {
      throw new Error(`${p.name} appears twice in one lineup; that is a bug, not a lineup.`);
    }
    seen.set(id, p);
  }
}

function assertRequired(lineup: SolvedLineup, players: OptPlayer[], required: Set<string>): void {
  const have = new Set(idsOf(lineup));
  for (const id of required) {
    if (have.has(id)) continue;
    const name = players.find((p) => p.player_dk_id === id)?.name ?? id;
    throw new Error(`Solve dropped ${name}; that is a bug, not a lineup.`);
  }
}

function shortfall(have: number, requested: number): never {
  if (have === 0) throw new Error("No lineup fits these locks and rules.");
  throw new Error(
    `Generated ${have} of ${requested} lineups; no additional lineup fits the remaining pool.`,
  );
}

export async function solveClassic(
  players: OptPlayer[],
  controls: SolveControls,
  rng: () => number = Math.random,
  kind: SlateKind = "classic",
  pairs: SlateCorr[] = [],
): Promise<SolvedLineup[]> {
  assertUniquePlayerIds(players);
  const conflict = flexConstructionError(controls) ?? classicForcedInError(players, controls);
  if (conflict) throw new Error(conflict);

  const lineups: SolvedLineup[] = [];
  const prior: string[][] = [];
  const counts = new Map<string, number>();
  const maxCount = Math.floor((controls.maxExposure / 100) * Math.max(1, controls.lineups));
  const excludes = new Set(controls.excludes);
  const required = requiredIds(players, controls, false);
  const exempt = scriptExemptIds(players, controls, false);
  const corrBonus = corrBonusByDkId(players, controls, pairs);

  for (let k = 0; k < controls.lineups; k++) {
    const proj = players.map((p) =>
      playerObjective(p, controls, kind, rng, corrBonus.get(p.player_dk_id) ?? 0),
    );
    const live = { ...controls, excludes: [...excludes] };
    const model = classicConstraints(players, live, proj);
    model.constraints.push(...addUniqueness(prior, players, controls.minPlayerDiff));
    const vars = await solveMip(`classic_${k}`, model.objective, model.constraints, model.binaries);
    const picked = vars ? selected(vars, players) : [];
    if (!vars || picked.length !== 9) shortfall(lineups.length, controls.lineups);
    assertLineupPlayerIds(picked);
    const lineup = assignClassic(picked, String(k));
    assertRequired(lineup, players, required);
    lineups.push(lineup);
    const ids = idsOf(lineup);
    prior.push(ids);
    for (const id of ids) {
      const next = (counts.get(id) ?? 0) + 1;
      counts.set(id, next);
      if (
        next >= maxCount &&
        !required.has(id) &&
        !exempt.has(id) &&
        !wouldBreakHardScript(id, players, controls, excludes)
      ) {
        excludes.add(id);
      }
    }
  }
  return lineups;
}

export async function solveShowdown(
  players: OptPlayer[],
  controls: SolveControls,
  rng: () => number = Math.random,
  kind: SlateKind = "showdown",
  pairs: SlateCorr[] = [],
): Promise<SolvedLineup[]> {
  const lineups: SolvedLineup[] = [];
  const prior: string[][] = [];
  const counts = new Map<string, number>();
  const maxCount = Math.floor((controls.maxExposure / 100) * Math.max(1, controls.lineups));
  const excludes = new Set(controls.excludes);
  const required = requiredIds(players, controls, true);
  const corrBonus = corrBonusByDkId(players, controls, pairs);

  for (let k = 0; k < controls.lineups; k++) {
    const proj = players.map((p) =>
      playerObjective(p, controls, kind, rng, corrBonus.get(p.player_dk_id) ?? 0),
    );
    const live = { ...controls, excludes: [...excludes] };
    const model = showdownConstraints(players, live, proj);
    model.constraints.push(...addShowdownUniqueness(prior, players, controls.minPlayerDiff));
    const vars = await solveMip(`showdown_${k}`, model.objective, model.constraints, model.binaries);
    const cpt = vars ? selected(vars, players, "c") : [];
    const flex = vars ? selected(vars, players, "f") : [];
    if (!vars || cpt.length !== 1 || flex.length !== 5 || flex.some((p) => playerKey(p) === playerKey(cpt[0]!))) {
      shortfall(lineups.length, controls.lineups);
    }
    assertLineupPlayerIds([cpt[0]!, ...flex]);
    const lineup = assignShowdown(cpt[0]!, flex, String(k));
    assertRequired(lineup, players, required);
    lineups.push(lineup);
    const ids = idsOf(lineup);
    prior.push(ids);
    for (const id of ids) {
      const next = (counts.get(id) ?? 0) + 1;
      counts.set(id, next);
      if (next >= maxCount && !required.has(id)) excludes.add(id);
    }
  }
  return lineups;
}

export async function solveSlate(
  players: OptPlayer[],
  controls: SolveControls,
  showdown: boolean,
  rng: () => number = Math.random,
  pairs: SlateCorr[] = [],
): Promise<SolvedLineup[]> {
  return showdown
    ? solveShowdown(players, controls, rng, "showdown", pairs)
    : solveClassic(players, controls, rng, "classic", pairs);
}
