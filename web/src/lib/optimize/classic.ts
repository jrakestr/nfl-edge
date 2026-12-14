import { isOptimizerV2Enabled } from "@/lib/config";
import { isStanceHard } from "./game-script";
import type { Constraint } from "./glpk";
import { teamOpponents } from "./pool";
import {
  DEFAULT_POS_BOUNDS,
  type FlexPos,
  type OptPlayer,
  type SolveControls,
} from "./types";

export function posRange(pos: FlexPos, controls: SolveControls): { lo: number; hi: number } {
  const def = DEFAULT_POS_BOUNDS[pos];
  const override = controls.posBounds?.[pos];
  const lo = override?.min ?? def.min;
  const hi = override?.max ?? def.max;
  if (!controls.flexEligible[pos]) return { lo, hi: lo };
  return { lo, hi };
}

export function posBound(
  pos: FlexPos,
  controls: SolveControls,
): Constraint["bound"] {
  const { lo, hi } = posRange(pos, controls);
  if (lo === hi) return { kind: "eq", val: lo };
  return { kind: "db", lo, up: hi };
}

/** Classic uses 7 non-QB/DST players. Return a message if the chosen bounds cannot make 7. */
export function flexConstructionError(controls: SolveControls): string | null {
  const rb = posRange("RB", controls);
  const wr = posRange("WR", controls);
  const te = posRange("TE", controls);
  const min = rb.lo + wr.lo + te.lo;
  const max = rb.hi + wr.hi + te.hi;
  if (min <= 7 && 7 <= max) return null;
  const fmt = (p: string, r: { lo: number; hi: number }) =>
    `${p} ${r.lo === r.hi ? r.lo : `${r.lo}–${r.hi}`}`;
  const parts = `${fmt("RB", rb)} + ${fmt("WR", wr)} + ${fmt("TE", te)}`;
  if (max < 7) {
    return `FLEX needs 7 skill players; ${parts} only make ${max}. Recheck a FLEX-eligible position.`;
  }
  return `FLEX needs 7 skill players; ${parts} need at least ${min}. Lower a position minimum.`;
}

const SKILL_WORD: Record<FlexPos, string> = {
  RB: "running backs",
  WR: "wide receivers",
  TE: "tight ends",
};

function usd(n: number): string {
  return `$${n.toLocaleString("en-US")}`;
}

/** Single-option Hard script slots that cannot be excluded mid-loop without causing infeasibility. */
export function scriptExemptIds(
  players: OptPlayer[],
  controls: SolveControls,
  showdown: boolean,
): Set<string> {
  const exempt = new Set<string>();
  if (showdown) return exempt;
  const exclSet = new Set(controls.excludes);
  const avail = players.filter((p) => !exclSet.has(p.player_dk_id));
  for (const stance of controls.gameScripts ?? []) {
    if (!isStanceHard(stance, controls.scriptMode)) continue;
    const gp = avail.filter((p) => p.game_id === stance.gameId);
    if (stance.script === "shootout") {
      const qbs = gp.filter((p) => p.position === "QB" && (!stance.team || p.team === stance.team));
      if (qbs.length === 1) exempt.add(qbs[0]!.player_dk_id);
    } else if (stance.script === "control") {
      const leadTeam = stance.team || gp[0]?.team;
      const rbs = gp.filter((p) => p.team === leadTeam && p.position === "RB");
      if (rbs.length === 1) exempt.add(rbs[0]!.player_dk_id);
    }
  }
  return exempt;
}

/** Locks, plus the stacked group when requireStack is on and the group has 2+ pool members. */
export function forcedInPlayers(players: OptPlayer[], controls: SolveControls): OptPlayer[] {
  const want = new Set(controls.locks);
  const stack = controls.stackIds.filter((id) => players.some((p) => p.player_dk_id === id));
  if (controls.requireStack && stack.length >= 2) {
    for (const id of stack) want.add(id);
  }
  return players.filter((p) => want.has(p.player_dk_id));
}

function gameLabel(gid: string): string {
  const parts = gid.split("_");
  return parts.length >= 4 ? `${parts[2]} @ ${parts[3]}` : gid;
}

/** Plain-language conflict(s) for an impossible classic pick set. Null if the set can be built. */
export function classicForcedInError(players: OptPlayer[], controls: SolveControls): string | null {
  const errors: string[] = [];
  const stances = controls.gameScripts ?? [];
  const exclSet = new Set(controls.excludes);
  const avail = players.filter((p) => !exclSet.has(p.player_dk_id));
  const hardShootouts = stances.filter(
    (s) => s.script === "shootout" && isStanceHard(s, controls.scriptMode),
  );
  if (hardShootouts.length > 1) {
    errors.push(
      `${hardShootouts.length} shootout game stacks selected; a classic lineup has 1 quarterback so pick 1 shootout game`,
    );
  }
  const forced = forcedInPlayers(players, controls);
  const qbs = forced.filter((p) => p.position === "QB").length;
  if (qbs > 1) errors.push(`${qbs} quarterbacks selected; a classic lineup has room for 1`);
  if (hardShootouts.length === 1) {
    const sh = hardShootouts[0]!;
    const minStack = Math.max(controls.stackN, 2);
    const minBring = Math.max(controls.bringBack, 1);
    if (qbs === 1) {
      const lockedQb = forced.find((p) => p.position === "QB")!;
      if (lockedQb.game_id && lockedQb.game_id !== sh.gameId) {
        errors.push(
          `${lockedQb.name} (${lockedQb.team}) is locked at QB, which conflicts with the ${gameLabel(sh.gameId)} shootout stack`,
        );
      } else if (sh.team && lockedQb.team !== sh.team) {
        errors.push(
          `${lockedQb.name} (${lockedQb.team}) is locked at QB, which conflicts with the ${sh.team} shootout stack`,
        );
      } else {
        const wrTeCount = avail.filter(
          (p) =>
            p.game_id === sh.gameId &&
            p.team === lockedQb.team &&
            (p.position === "WR" || p.position === "TE"),
        ).length;
        if (wrTeCount < minStack) {
          errors.push(
            `${lockedQb.team} only has ${wrTeCount} WR/TE available in the pool (Hard Shootout needs ${minStack}); switch to Soft mode or widen filters`,
          );
        }
        const oppSkillCount = avail.filter(
          (p) =>
            p.game_id === sh.gameId &&
            p.team !== lockedQb.team &&
            p.position !== "QB" &&
            p.position !== "DST",
        ).length;
        if (oppSkillCount < minBring) {
          errors.push(
            `${gameLabel(sh.gameId)} only has ${oppSkillCount} opposing skill player available for ${lockedQb.team} bring-back (needs ${minBring})`,
          );
        }
      }
    } else if (qbs === 0) {
      const gamePlayers = avail.filter((p) => p.game_id === sh.gameId);
      const qbCandidates = gamePlayers.filter(
        (p) => p.position === "QB" && (!sh.team || p.team === sh.team),
      );
      if (qbCandidates.length === 0) {
        errors.push(
          `No QB available in ${gameLabel(sh.gameId)}${sh.team ? ` (${sh.team})` : ""} for Hard Shootout stack`,
        );
      } else {
        const qbTeams = [...new Set(qbCandidates.map((p) => p.team))];
        const viable = qbTeams.some((tm) => {
          const wrTe = gamePlayers.filter(
            (p) => p.team === tm && (p.position === "WR" || p.position === "TE"),
          ).length;
          const bring = gamePlayers.filter(
            (p) => p.team !== tm && p.position !== "QB" && p.position !== "DST",
          ).length;
          return wrTe >= minStack && bring >= minBring;
        });
        if (!viable) {
          const firstTm = qbTeams[0]!;
          const wrTe = gamePlayers.filter(
            (p) => p.team === firstTm && (p.position === "WR" || p.position === "TE"),
          ).length;
          errors.push(
            `${firstTm} only has ${wrTe} WR/TE available in the pool for a ${minStack}-player Hard Shootout stack; switch to Soft mode or adjust stack size`,
          );
        }
      }
    }
  }
  const hardControls = stances.filter(
    (s) => s.script === "control" && isStanceHard(s, controls.scriptMode),
  );
  if (hardControls.length > 0) {
    const rbMax = posRange("RB", controls).hi;
    const hardCtrlTeams = new Set<string>();
    for (const st of hardControls) {
      const gp = avail.filter((p) => p.game_id === st.gameId);
      const leadTeam = st.team || gp[0]?.team || "";
      if (leadTeam) hardCtrlTeams.add(`${st.gameId}::${leadTeam}`);
      const rbs = gp.filter((p) => p.team === leadTeam && p.position === "RB").length;
      if (rbs === 0) {
        errors.push(
          `${leadTeam || gameLabel(st.gameId)} has no RB available for Hard Control (${gameLabel(st.gameId)})`,
        );
      }
    }
    const extraLockedRbs = forced.filter(
      (p) => p.position === "RB" && !hardCtrlTeams.has(`${p.game_id ?? ""}::${p.team}`),
    ).length;
    const neededRbs = hardControls.length + extraLockedRbs;
    if (neededRbs > rbMax) {
      errors.push(
        `${hardControls.length} Hard Control script${hardControls.length === 1 ? "" : "s"}${extraLockedRbs ? ` plus ${extraLockedRbs} locked RB` : ""} require ${neededRbs} RBs, exceeding the ${rbMax}-RB limit; switch Control games to Soft mode`,
      );
    }
  }
  for (const sh of hardShootouts) {
    const clash = stances.find(
      (s) =>
        s.gameId === sh.gameId &&
        (s.script === "fade" || s.script === "grind") &&
        isStanceHard(s, controls.scriptMode),
    );
    if (clash) {
      errors.push(
        `${gameLabel(sh.gameId)} cannot be both Hard Shootout and Hard ${clash.script}`,
      );
    }
  }
  const dsts = forced.filter((p) => p.position === "DST").length;
  if (dsts > 1) errors.push(`${dsts} defenses selected; a classic lineup has room for 1`);
  if (forced.length > 9) errors.push(`${forced.length} players selected; a classic lineup has room for 9`);
  const sal = forced.reduce((s, p) => s + p.salary, 0);
  if (sal > controls.salaryCap) {
    errors.push(`Forced-in players cost ${usd(sal)}; the cap is ${usd(controls.salaryCap)}`);
  }
  for (const pos of ["RB", "WR", "TE"] as FlexPos[]) {
    const n = forced.filter((p) => p.position === pos).length;
    const { hi } = posRange(pos, controls);
    if (n > hi) errors.push(`${n} ${SKILL_WORD[pos]} selected; a classic lineup has room for ${hi}`);
  }
  const skill = forced.filter((p) => p.position === "RB" || p.position === "WR" || p.position === "TE").length;
  if (skill > 7) errors.push(`${skill} skill players selected; a classic lineup has room for 7`);

  if (isOptimizerV2Enabled() && controls.noRbVsDst) {
    const opp = teamOpponents(players);
    for (const rb of forced.filter((p) => p.position === "RB")) {
      const oppTeam = opp.get(rb.team);
      if (!oppTeam) continue;
      const oppDst = forced.find((p) => p.position === "DST" && p.team === oppTeam);
      if (oppDst) {
        errors.push(
          `${rb.name} (${rb.team}) conflicts with locked ${oppDst.name} (${oppDst.team}) while No RB vs opposing DST is on`,
        );
      }
    }
  }
  if (isOptimizerV2Enabled() && controls.maxPerGame != null && controls.maxPerGame > 0) {
    const byGame = new Map<string, number>();
    for (const p of forced) {
      if (!p.game_id) continue;
      byGame.set(p.game_id, (byGame.get(p.game_id) ?? 0) + 1);
    }
    for (const [gid, count] of byGame) {
      if (count > controls.maxPerGame) {
        errors.push(
          `${count} forced-in players from ${gameLabel(gid)} exceed Max ${controls.maxPerGame} per game`,
        );
      }
    }
  }
  return errors.length ? errors.join(". ") : null;
}

export function classicConstraints(
  players: OptPlayer[],
  controls: SolveControls,
  proj: number[],
): { objective: { name: string; coef: number }[]; constraints: Constraint[]; binaries: string[] } {
  const n = players.length;
  const x = (i: number) => `x${i}`;
  const binaries = players.map((_, i) => x(i));
  const byPos = (pos: string) =>
    players.map((p, i) => ({ i, p })).filter(({ p }) => p.position === pos);
  const vars = (idxs: number[], coef = 1) => idxs.map((i) => ({ name: x(i), coef }));

  const objective = players.map((p, i) => ({
    name: x(i),
    coef: proj[i]! + 1e-6 * p.value,
  }));

  const constraints: Constraint[] = [
    { name: "size", vars: vars([...Array(n).keys()]), bound: { kind: "eq", val: 9 } },
    { name: "qb", vars: vars(byPos("QB").map(({ i }) => i)), bound: { kind: "eq", val: 1 } },
    { name: "rb", vars: vars(byPos("RB").map(({ i }) => i)), bound: posBound("RB", controls) },
    { name: "wr", vars: vars(byPos("WR").map(({ i }) => i)), bound: posBound("WR", controls) },
    { name: "te", vars: vars(byPos("TE").map(({ i }) => i)), bound: posBound("TE", controls) },
    { name: "dst", vars: vars(byPos("DST").map(({ i }) => i)), bound: { kind: "eq", val: 1 } },
    {
      name: "salary_hi",
      vars: players.map((p, i) => ({ name: x(i), coef: p.salary })),
      bound: { kind: "up", val: controls.salaryCap },
    },
    {
      name: "salary_lo",
      vars: players.map((p, i) => ({ name: x(i), coef: p.salary })),
      bound: { kind: "lo", val: controls.minSalary },
    },
  ];

  const teams = [...new Set(players.map((p) => p.team))];
  for (const team of teams) {
    const idxs = players.map((p, i) => (p.team === team ? i : -1)).filter((i) => i >= 0);
    constraints.push({
      name: `team_${team}`,
      vars: vars(idxs),
      bound: { kind: "up", val: controls.maxPerTeam },
    });
  }

  const opp = teamOpponents(players);
  for (const team of teams) {
    const qbIdx = players.map((p, i) => (p.position === "QB" && p.team === team ? i : -1)).filter((i) => i >= 0);
    if (!qbIdx.length) continue;
    if (controls.stackN > 0) {
      const wrte = players
        .map((p, i) => ((p.position === "WR" || p.position === "TE") && p.team === team ? i : -1))
        .filter((i) => i >= 0);
      constraints.push({
        name: `stack_${team}`,
        vars: [...vars(wrte, 1), ...vars(qbIdx, -controls.stackN)],
        bound: { kind: "lo", val: 0 },
      });
    }
    const oppTeam = opp.get(team);
    if (oppTeam && controls.bringBack > 0) {
      const bring = players
        .map((p, i) => (p.team === oppTeam && p.position !== "DST" ? i : -1))
        .filter((i) => i >= 0);
      constraints.push({
        name: `bring_${team}`,
        vars: [...vars(bring, 1), ...vars(qbIdx, -controls.bringBack)],
        bound: { kind: "lo", val: 0 },
      });
    }
    if (controls.noQbVsDst && oppTeam) {
      const dst = players
        .map((p, i) => (p.position === "DST" && p.team === oppTeam ? i : -1))
        .filter((i) => i >= 0);
      if (dst.length) {
        constraints.push({
          name: `qbdst_${team}`,
          vars: [...vars(qbIdx, 1), ...vars(dst, 1)],
          bound: { kind: "up", val: 1 },
        });
      }
    }
  }

  if (isOptimizerV2Enabled() && controls.noRbVsDst) {
    for (const team of teams) {
      const oppTeam = opp.get(team);
      if (!oppTeam) continue;
      const rbIdx = players
        .map((p, i) => (p.position === "RB" && p.team === team ? i : -1))
        .filter((i) => i >= 0);
      const dst = players
        .map((p, i) => (p.position === "DST" && p.team === oppTeam ? i : -1))
        .filter((i) => i >= 0);
      if (rbIdx.length && dst.length) {
        constraints.push({
          name: `rbdst_${team}`,
          vars: [...vars(rbIdx, 1), ...vars(dst, 1)],
          bound: { kind: "up", val: 1 },
        });
      }
    }
  }

  if (isOptimizerV2Enabled() && controls.maxPerGame != null && controls.maxPerGame > 0) {
    const byGame = new Map<string, number[]>();
    for (let i = 0; i < n; i++) {
      const gid = players[i]!.game_id;
      if (!gid) continue;
      const list = byGame.get(gid) ?? [];
      list.push(i);
      byGame.set(gid, list);
    }
    for (const [gid, idxs] of byGame) {
      if (idxs.length <= controls.maxPerGame) continue;
      constraints.push({
        name: `maxgame_${gid}`,
        vars: vars(idxs),
        bound: { kind: "up", val: controls.maxPerGame },
      });
    }
  }

  if (isOptimizerV2Enabled() && controls.maxLineupOwn != null && controls.maxLineupOwn > 0) {
    constraints.push({
      name: "max_own",
      vars: players.map((p, i) => ({ name: x(i), coef: (p.proj_own ?? 0) * 100 })),
      bound: { kind: "up", val: controls.maxLineupOwn },
    });
  }

  const lockSet = new Set(controls.locks);
  const exclSet = new Set(controls.excludes);
  for (let i = 0; i < n; i++) {
    const id = players[i]!.player_dk_id;
    if (lockSet.has(id)) {
      constraints.push({ name: `lock_${id}`, vars: vars([i]), bound: { kind: "eq", val: 1 } });
    }
    if (exclSet.has(id)) {
      constraints.push({ name: `excl_${id}`, vars: vars([i]), bound: { kind: "eq", val: 0 } });
    }
  }

  const stack = controls.stackIds.filter((id) => players.some((p) => p.player_dk_id === id));
  if (stack.length >= 2) {
    const first = players.findIndex((p) => p.player_dk_id === stack[0]);
    for (const id of stack.slice(1)) {
      const j = players.findIndex((p) => p.player_dk_id === id);
      constraints.push({
        name: `stk_${stack[0]}_${id}`,
        vars: [
          { name: x(first), coef: 1 },
          { name: x(j), coef: -1 },
        ],
        bound: { kind: "eq", val: 0 },
      });
    }
    if (controls.requireStack) {
      constraints.push({
        name: `stk_req_${stack[0]}`,
        vars: vars([first]),
        bound: { kind: "eq", val: 1 },
      });
    }
  }

  for (const stance of controls.gameScripts ?? []) {
    if (!isStanceHard(stance, controls.scriptMode)) continue;
    const gid = stance.gameId;
    const gameIdxs = players
      .map((p, i) => (p.game_id === gid ? i : -1))
      .filter((i) => i >= 0);
    if (!gameIdxs.length) continue;

    if (stance.script === "shootout") {
      // Primary shootout stack: QB must come from this game (or stance.team if specified),
      // with >= 2 same-team pass catchers (WR/TE) and >= 1 opposing skill player (RB/WR/TE),
      // and neither team's DST in this game is allowed.
      const qbIdxs = gameIdxs.filter(
        (i) => players[i]!.position === "QB" && (!stance.team || players[i]!.team === stance.team),
      );
      if (qbIdxs.length) {
        constraints.push({
          name: `script_shootout_qb_${gid}`,
          vars: vars(qbIdxs),
          bound: { kind: "eq", val: 1 },
        });
      }
      const gameTeams = [...new Set(gameIdxs.map((i) => players[i]!.team))];
      for (const tm of gameTeams) {
        if (stance.team && tm !== stance.team) continue;
        const tmQb = gameIdxs.filter((i) => players[i]!.team === tm && players[i]!.position === "QB");
        const tmWrTe = gameIdxs.filter(
          (i) => players[i]!.team === tm && (players[i]!.position === "WR" || players[i]!.position === "TE"),
        );
        const oppSkill = gameIdxs.filter(
          (i) => players[i]!.team !== tm && players[i]!.position !== "QB" && players[i]!.position !== "DST",
        );
        const minStack = Math.max(controls.stackN, 2);
        const minBring = Math.max(controls.bringBack, 1);
        if (tmQb.length && tmWrTe.length >= minStack) {
          constraints.push({
            name: `script_shootout_stk_${gid}_${tm}`,
            vars: [...vars(tmWrTe, 1), ...vars(tmQb, -minStack)],
            bound: { kind: "lo", val: 0 },
          });
        }
        if (tmQb.length && oppSkill.length >= minBring) {
          constraints.push({
            name: `script_shootout_opp_${gid}_${tm}`,
            vars: [...vars(oppSkill, 1), ...vars(tmQb, -minBring)],
            bound: { kind: "lo", val: 0 },
          });
        }
      }
      const gameDsts = gameIdxs.filter(
        (i) => players[i]!.position === "DST" && !lockSet.has(players[i]!.player_dk_id),
      );
      if (gameDsts.length) {
        constraints.push({
          name: `script_shootout_nodst_${gid}`,
          vars: vars(gameDsts),
          bound: { kind: "eq", val: 0 },
        });
      }
    } else if (stance.script === "control") {
      // Game-control / blowout script for stance.team:
      // requires >= 1 RB from the controlling team and blocks opposing RBs (unless locked).
      const leadTeam = stance.team || players[gameIdxs[0]!]!.team;
      const leadRbs = gameIdxs.filter(
        (i) => players[i]!.team === leadTeam && players[i]!.position === "RB",
      );
      if (leadRbs.length) {
        constraints.push({
          name: `script_ctrl_rb_${gid}`,
          vars: vars(leadRbs),
          bound: { kind: "lo", val: 1 },
        });
      }
      const trailRbs = gameIdxs.filter(
        (i) =>
          players[i]!.team !== leadTeam &&
          players[i]!.position === "RB" &&
          !lockSet.has(players[i]!.player_dk_id),
      );
      if (trailRbs.length) {
        constraints.push({
          name: `script_ctrl_notrailrb_${gid}`,
          vars: vars(trailRbs),
          bound: { kind: "eq", val: 0 },
        });
      }
    } else if (stance.script === "grind") {
      // Defensive grind: cap total players from this game to <= 2 and exclude unlocked QBs from this game.
      const unlockedQbs = gameIdxs.filter(
        (i) => players[i]!.position === "QB" && !lockSet.has(players[i]!.player_dk_id),
      );
      if (unlockedQbs.length) {
        constraints.push({
          name: `script_grind_noqb_${gid}`,
          vars: vars(unlockedQbs),
          bound: { kind: "eq", val: 0 },
        });
      }
      const lockedInGame = gameIdxs.filter((i) => lockSet.has(players[i]!.player_dk_id)).length;
      constraints.push({
        name: `script_grind_cap_${gid}`,
        vars: vars(gameIdxs),
        bound: { kind: "up", val: Math.max(2, lockedInGame) },
      });
    } else if (stance.script === "fade") {
      // Full game fade: exclude all unlocked non-DST players from this game.
      const fadeIdxs = gameIdxs.filter(
        (i) => players[i]!.position !== "DST" && !lockSet.has(players[i]!.player_dk_id),
      );
      if (fadeIdxs.length) {
        constraints.push({
          name: `script_fade_${gid}`,
          vars: vars(fadeIdxs),
          bound: { kind: "eq", val: 0 },
        });
      }
    }
  }

  return { objective, constraints, binaries };
}

export function addUniqueness(
  priorIds: string[][],
  players: OptPlayer[],
  minDiff = 3,
): Constraint[] {
  if (minDiff <= 0) return [];
  return priorIds.map((ids, li) => {
    const set = new Set(ids);
    const vars = players
      .map((p, i) => (set.has(p.player_dk_id) ? { name: `x${i}`, coef: 1 } : null))
      .filter((v): v is { name: string; coef: number } => v != null);
    return { name: `uniq_${li}`, vars, bound: { kind: "up" as const, val: ids.length - minDiff } };
  });
}
