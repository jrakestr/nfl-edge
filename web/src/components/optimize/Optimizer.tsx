"use client";

import { useMemo, useState } from "react";
import { GameStrip } from "@/components/shell/GameStrip";
import { useGamesSelection } from "@/components/shell/GamesSelection";
import { SlateSelector } from "@/components/shell/SlateSelector";
import { selectedOnSlate } from "@/lib/games-param";
import type { StripGame } from "@/lib/kickoff";
import { LineupCard } from "@/components/dfs/LineupCard";
import { GameScriptBuilder } from "@/components/optimize/GameScriptBuilder";
import { PhraseBox } from "@/components/optimize/PhraseBox";
import { StackSuggestions } from "@/components/optimize/StackSuggestions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { formatUploadCsv, uploadFilename } from "@/lib/dfs-upload";
import { OPTIMIZER_V2_ENABLED } from "@/lib/config";
import { fallbackNotice } from "@/lib/slate";
import { useSlatePicks } from "@/lib/slate-picks";
import { classicForcedInError, flexConstructionError, scriptExemptIds } from "@/lib/optimize/classic";
import {
  CONSTRUCTION_LABEL,
  profile,
  profileDrift,
  toSolveControls,
  type ConstructionId,
} from "@/lib/optimize/construction";
import { applySolveControls, parseSolveControls } from "@/lib/optimize/controls-url";
import { POINT_SOURCE_LABEL, POINT_SOURCES, projectionPoints } from "@/lib/optimize/points";
import { PROJECTION_MINIMUM, defenseOnDkPoints, poolFromPlayers } from "@/lib/optimize/pool";
import { type FlexPos, type SolveControls, type SolvedLineup } from "@/lib/optimize/types";
import { useUrlBoundState } from "@/lib/url-bound-state";
import type { SlateCorr } from "@/lib/optimize/stack-suggestions";
import type { DfsLineup, WeekPlayer } from "@/lib/types";

function asDfs(lu: SolvedLineup): DfsLineup {
  return {
    lineup_id: lu.lineup_id,
    salary_used: lu.salary_used,
    stack: lu.stack,
    proj_fpts: lu.proj_fpts,
    sim_win_pct: null,
    sim_roi: null,
    players: lu.players.map((p) => ({ slot: p.slot, name: p.name, dk_id: p.dk_id })),
  };
}

function numField(
  label: string,
  value: number,
  onChange: (n: number) => void,
  min: number,
  max: number,
  step = 1,
) {
  return (
    <label className="flex min-w-24 flex-col gap-1">
      <span className="t-colhead text-muted-foreground">{label}</span>
      <Input
        type="number"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => {
          const n = Number(e.target.value);
          if (Number.isFinite(n)) onChange(Math.min(max, Math.max(min, n)));
        }}
      />
    </label>
  );
}

function optionalNumField(
  label: string,
  value: number | null | undefined,
  onChange: (n: number | null) => void,
  min: number,
  max: number,
  step = 1,
  placeholder = "Off",
) {
  return (
    <label className="flex min-w-24 flex-col gap-1">
      <span className="t-colhead text-muted-foreground">{label}</span>
      <Input
        type="number"
        min={min}
        max={max}
        step={step}
        placeholder={placeholder}
        value={value ?? ""}
        onChange={(e) => {
          const raw = e.target.value.trim();
          if (!raw) {
            onChange(null);
            return;
          }
          const n = Number(raw);
          if (Number.isFinite(n)) onChange(Math.min(max, Math.max(min, n)));
        }}
      />
    </label>
  );
}

export function Optimizer({
  week,
  site,
  slate,
  slates = [],
  slateId = "",
  runId = null,
  players = [],
  pairs = [],
  simLineups = [],
  teams = {},
  positions = {},
  salaryNames = [],
  fallbackFrom = null,
  buildInProgress = false,
  strip = [],
}: {
  week: number | string;
  site: string;
  slate: string;
  slates?: string[];
  slateId?: string;
  runId?: string | null;
  players?: WeekPlayer[];
  pairs?: SlateCorr[];
  simLineups?: DfsLineup[];
  teams?: Record<string, string>;
  positions?: Record<string, string>;
  salaryNames?: string[];
  fallbackFrom?: string | null;
  buildInProgress?: boolean;
  strip?: StripGame[];
}) {
  const showdown = slate.startsWith("showdown");
  const { picks, setPicks } = useSlatePicks(slateId);
  const { selected: selectedGames } = useGamesSelection();
  const [controls, setControls] = useUrlBoundState({
    parse: (sp) => parseSolveControls(sp, showdown),
    apply: (next, base) => applySolveControls(next, base, showdown),
  });
  const [yours, setYours] = useState<SolvedLineup[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [tab, setTab] = useState("yours");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const visible = useMemo(() => {
    const active = selectedOnSlate(
      selectedGames,
      strip.map((g) => g.game_id),
    );
    if (!active.length) return players;
    const set = new Set(active);
    return players.filter((p) => p.game_id != null && set.has(p.game_id));
  }, [players, selectedGames, strip]);
  const { pool, poolError, omitted, dstOnDk } = useMemo(() => {
    const opts = { uniquePlayerId: !showdown };
    const empty = { pool: [] as ReturnType<typeof poolFromPlayers>, poolError: null as string | null, omitted: 0, dstOnDk: 0 };
    try {
      const pool = poolFromPlayers(visible, { ...opts, points: controls.points });
      const ids = new Set(pool.map((p) => p.player_dk_id));
      const dstOnDk = visible.filter(
        (p) => p.player_dk_id != null && ids.has(p.player_dk_id) && defenseOnDkPoints(p, controls.points),
      ).length;
      if (controls.points === "dk") return { ...empty, pool };
      const dk = poolFromPlayers(visible, { ...opts, points: "dk" });
      return { pool, poolError: null, omitted: dk.filter((p) => !ids.has(p.player_dk_id)).length, dstOnDk };
    } catch (e) {
      return {
        ...empty,
        poolError: e instanceof Error ? e.message : "A player appears twice in this slate's pool.",
      };
    }
  }, [visible, showdown, controls.points]);
  const yoursTeams = useMemo(() => {
    const m = { ...teams };
    for (const lu of yours) {
      for (const p of lu.players) m[p.name.toLowerCase()] = p.team;
    }
    return m;
  }, [teams, yours]);

  function patch(partial: Partial<SolveControls>) {
    setControls((c) => ({
      ...c,
      ...partial,
      flexEligible: { ...c.flexEligible, ...partial.flexEligible },
    }));
    if (partial.points != null && partial.points !== controls.points) {
      setYours([]);
      setSelected(new Set());
    }
  }

  function chooseConstruction(id: ConstructionId) {
    const kind = showdown ? "showdown" : "classic";
    setControls((c) =>
      toSolveControls(id, profile(kind, id), {
        ...c,
        locks: c.locks,
        excludes: c.excludes,
        stackIds: c.stackIds,
        flexEligible: c.flexEligible,
        salaryCap: c.salaryCap,
        maxPerTeam: c.maxPerTeam,
      }),
    );
  }

  const kind = showdown ? "showdown" : "classic";
  const drifted = profileDrift(controls, kind);
  const exemptNames = useMemo(() => {
    const ids = scriptExemptIds(
      pool,
      { ...controls, locks: picks.lock, excludes: picks.excl, stackIds: picks.stack },
      showdown,
    );
    if (ids.size === 0) return [];
    return pool.filter((p) => ids.has(p.player_dk_id)).map((p) => p.name);
  }, [pool, controls, picks.lock, picks.excl, picks.stack, showdown]);

  const poolByDk = useMemo(() => new Map(pool.map((p) => [p.player_dk_id, p])), [pool]);

  function lineupGuardrailPills(lu: SolvedLineup): string[] {
    if (!OPTIMIZER_V2_ENABLED || showdown) return [];
    const pills: string[] = [];
    if (controls.noRbVsDst) pills.push("No RB vs DST");
    if (controls.maxPerGame != null && controls.maxPerGame > 0) {
      const counts = new Map<string, number>();
      for (const pl of lu.players) {
        const gid = poolByDk.get(pl.dk_id)?.game_id;
        if (gid) counts.set(gid, (counts.get(gid) ?? 0) + 1);
      }
      const peak = counts.size ? Math.max(...counts.values()) : 0;
      pills.push(`${peak}/${controls.maxPerGame} max/game`);
    }
    if (controls.maxLineupOwn != null && controls.maxLineupOwn > 0) {
      pills.push(`Own <= ${controls.maxLineupOwn}%`);
    }
    return pills;
  }

  async function generate() {
    const visibleIds = new Set(visible.map((p) => p.player_dk_id).filter((id): id is string => Boolean(id)));
    const missingLocks = picks.lock.filter(
      (id) => players.some((p) => p.player_dk_id === id) && !visibleIds.has(id),
    );
    if (missingLocks.length) {
      const names = missingLocks.map(
        (id) => players.find((p) => p.player_dk_id === id)?.display_name ?? id,
      );
      setError(
        names.length === 1
          ? `${names[0]} is locked but not in the selected games`
          : `${names.join(", ")} are locked but not in the selected games`,
      );
      return;
    }
    const live = {
      ...controls,
      locks: picks.lock,
      excludes: picks.excl,
      stackIds: picks.stack,
    };
    if (controls.points !== "dk") {
      const label = POINT_SOURCE_LABEL[controls.points];
      const dkIds = new Set(
        poolFromPlayers(visible, { uniquePlayerId: !showdown, points: "dk" }).map((p) => p.player_dk_id),
      );
      const blocked = picks.lock.filter((id) => dkIds.has(id) && !pool.some((p) => p.player_dk_id === id));
      if (blocked.length) {
        const names = blocked.map((id) => {
          const player = visible.find((p) => p.player_dk_id === id);
          if (!player) return id;
          const pts = projectionPoints(player, controls.points);
          if (pts == null) return `${player.display_name} has no ${label} points`;
          if (player.position !== "DST" && pts < PROJECTION_MINIMUM) {
            return `${player.display_name}'s ${label} points are under ${PROJECTION_MINIMUM}`;
          }
          return player.display_name;
        });
        setError(names.join(". "));
        return;
      }
      if (!showdown && !pool.some((p) => p.position === "DST")) {
        setError(`No defense has ${label} points.`);
        return;
      }
    }
    if (!showdown) {
      const conflict = flexConstructionError(live) ?? classicForcedInError(pool, live);
      if (conflict) {
        setError(conflict);
        return;
      }
    }
    setBusy(true);
    setError(null);
    try {
      const { solveSlate } = await import("@/lib/optimize/solve");
      const result = await solveSlate(pool, live, showdown, Math.random, pairs);
      setYours(result);
      setSelected(new Set(result.map((l) => l.lineup_id)));
      setTab("yours");
      if (result.length === 0) setError("No feasible lineups for these locks and rules.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Solve failed");
    } finally {
      setBusy(false);
    }
  }

  function startFrom(lu: DfsLineup) {
    const lock = lu.players.map((p) => p.dk_id).filter((id): id is string => Boolean(id));
    setPicks({ lock, excl: picks.excl, stack: picks.stack });
    setTab("yours");
  }

  function download() {
    if (!runId) return;
    const picked = yours.filter((l) => selected.has(l.lineup_id)).map(asDfs);
    if (!picked.length) return;
    const csv = formatUploadCsv(picked);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = uploadFilename(slateId, runId, "user-optimized");
    a.click();
    URL.revokeObjectURL(a.href);
  }

  return (
    <div className="flex flex-col gap-4">
      <header className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="t-title">Optimize</h1>
          <Button type="button" size="sm" disabled={!runId || selected.size === 0} onClick={download}>
            Export selected
          </Button>
        </div>
        <SlateSelector week={week} site={site} page="optimize" slate={slate} slates={slates} />
        {fallbackFrom ? <p className="t-caption text-warn">{fallbackNotice(fallbackFrom)}</p> : null}
        {buildInProgress ? (
          <p className="t-caption text-warn" role="note">
            Sunday build in progress
          </p>
        ) : null}
      </header>
      {strip.length ? <GameStrip games={strip} /> : null}

      <section className="card p-4" aria-label="Optimizer settings">
        <div className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Construction">
          {(["cash", "single", "mass"] as const).map((id) => (
            <Button
              key={id}
              type="button"
              size="sm"
              variant={controls.construction === id ? "secondary" : "outline"}
              onClick={() => chooseConstruction(id)}
            >
              {CONSTRUCTION_LABEL[id]}
            </Button>
          ))}
        </div>
        {drifted.length ? (
          <p className="t-caption text-foreground">
            Differs from {CONSTRUCTION_LABEL[controls.construction]}: {drifted.join(", ")}
          </p>
        ) : null}
        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Point source">
          <span className="t-colhead text-muted-foreground">Points</span>
          {POINT_SOURCES.map((id) => (
            <Button
              key={id}
              type="button"
              size="sm"
              variant={controls.points === id ? "secondary" : "outline"}
              onClick={() => patch({ points: id })}
            >
              {POINT_SOURCE_LABEL[id]}
            </Button>
          ))}
        </div>
        {controls.points !== "dk" ? (
          <p className="t-caption text-muted-foreground">
            Lineups use {POINT_SOURCE_LABEL[controls.points]}. Cash uses that number instead of the sim floor.
            Single Entry subtracts ownership and does not add the sim ceiling.
            {omitted > 0
              ? ` ${omitted} ${omitted === 1 ? "player" : "players"} in the DK pool ${omitted === 1 ? "has" : "have"} no usable ${POINT_SOURCE_LABEL[controls.points]} number.`
              : ""}
            {dstOnDk > 0
              ? ` ${dstOnDk === 1 ? "Defense stays" : "Defenses stay"} on DK pts, because ${POINT_SOURCE_LABEL[controls.points]} is blank for them.`
              : ""}
          </p>
        ) : null}
        <div className="flex flex-wrap items-end gap-3">
          {numField("Lineups", controls.lineups, (lineups) => patch({ lineups }), 1, 20)}
          {numField("Cap", controls.salaryCap, (salaryCap) => patch({ salaryCap }), 0, 100000, 100)}
          {numField("Min salary", controls.minSalary, (minSalary) => patch({ minSalary }), 0, 100000, 100)}
          {numField("Max exp %", controls.maxExposure, (maxExposure) => patch({ maxExposure }), 0, 100)}
          {numField("Max / team", controls.maxPerTeam, (maxPerTeam) => patch({ maxPerTeam }), 1, 9)}
          {numField("Random %", controls.randomness, (randomness) => patch({ randomness }), 0, 30)}
          {!showdown
            ? numField("QB + n WR/TE", controls.stackN, (stackN) => patch({ stackN }), 0, 3)
            : null}
          {!showdown
            ? numField("Bring-back", controls.bringBack, (bringBack) => patch({ bringBack }), 0, 2)
            : null}
          {!showdown
            ? (["RB", "WR", "TE"] as FlexPos[]).map((pos) => (
                <label key={pos} className="flex items-center gap-2 pb-1 t-body text-foreground">
                  <input
                    type="checkbox"
                    className="size-4"
                    checked={controls.flexEligible[pos]}
                    onChange={(e) =>
                      patch({ flexEligible: { ...controls.flexEligible, [pos]: e.target.checked } })
                    }
                  />
                  FLEX {pos}
                </label>
              ))
            : null}
          {!showdown ? (
            <label className="flex items-center gap-2 pb-1 t-body text-foreground">
              <input
                type="checkbox"
                className="size-4"
                checked={controls.noQbVsDst}
                onChange={(e) => patch({ noQbVsDst: e.target.checked })}
              />
              No QB vs opposing DST
            </label>
          ) : null}
          {!showdown && OPTIMIZER_V2_ENABLED ? (
            <label className="flex items-center gap-2 pb-1 t-body text-foreground">
              <input
                type="checkbox"
                className="size-4"
                checked={Boolean(controls.noRbVsDst)}
                onChange={(e) => patch({ noRbVsDst: e.target.checked })}
              />
              No RB vs opposing DST
            </label>
          ) : null}
          {!showdown ? (
            <label className="flex items-center gap-2 pb-1 t-body text-foreground">
              <input
                type="checkbox"
                className="size-4"
                checked={controls.requireStack}
                onChange={(e) => patch({ requireStack: e.target.checked })}
              />
              Require stacked group
            </label>
          ) : null}
          {!showdown && OPTIMIZER_V2_ENABLED
            ? optionalNumField(
                "Max / game",
                controls.maxPerGame,
                (maxPerGame) => patch({ maxPerGame }),
                2,
                6,
              )
            : null}
          {OPTIMIZER_V2_ENABLED
            ? optionalNumField(
                "Max own %",
                controls.maxLineupOwn,
                (maxLineupOwn) => patch({ maxLineupOwn }),
                10,
                300,
                5,
              )
            : null}
          {OPTIMIZER_V2_ENABLED
            ? numField(
                "Leverage",
                controls.leverageWeight ?? 0,
                (leverageWeight) => patch({ leverageWeight }),
                0,
                2,
                0.25,
              )
            : null}
          {OPTIMIZER_V2_ENABLED
            ? numField(
                "Stack corr",
                controls.corrWeight ?? 0,
                (corrWeight) => patch({ corrWeight }),
                0,
                2,
                0.25,
              )
            : null}
          <Button type="button" disabled={busy || pool.length === 0} onClick={generate}>
            {busy ? "Solving…" : "Generate"}
          </Button>
        </div>
        <GameScriptBuilder
          players={pool}
          controls={controls}
          showdown={showdown}
          onChange={patch}
        />
        <PhraseBox
          pool={pool}
          week={week}
          site={site}
          slate={slate}
          lock={picks.lock}
          stack={picks.stack}
          onApply={({ patch, excl, stack }) => {
            if (patch && Object.keys(patch).length) {
              setControls((c) => ({ ...c, ...patch }));
            }
            if (excl.length || stack.length) {
              setPicks({
                ...picks,
                excl: excl.length ? [...new Set([...picks.excl, ...excl])] : picks.excl,
                stack: stack.length ? [...new Set([...picks.stack, ...stack])] : picks.stack,
              });
            }
          }}
        />
        <p className="mt-2 t-caption">
          Elevated-by-injury marks backups whose starter is out. The sim does not reallocate vacated
          share, so the projection is still a backup&apos;s prior — useful as a human override, not as
          the model&apos;s opinion.
          {pool.some((p) => p.depthAsOf)
            ? ` Depth snapshot ${pool.find((p) => p.depthAsOf)?.depthAsOf}.`
            : ""}
        </p>
        <p className="mt-3 t-caption">
          Pool {pool.length} · locked {picks.lock.length} · excluded {picks.excl.length}
        </p>
        <p className="t-caption">Max exposure does not apply to locked players or a required stack.</p>
        {exemptNames.length > 0 ? (
          <p className="t-caption text-foreground">
            <span className="mr-1.5 rounded-sm bg-muted px-1.5 py-0.5 font-medium">
              Script Locked (Exempt from {controls.maxExposure}% Cap)
            </span>
            {exemptNames.join(", ")}
          </p>
        ) : null}
        <StackSuggestions
          players={players}
          pairs={pairs}
          locks={picks.lock}
          excludes={picks.excl}
          stack={picks.stack}
          onAdd={(partnerDkId, anchorDkId) => {
            const next = new Set(picks.stack);
            next.add(partnerDkId);
            next.add(anchorDkId);
            setPicks({ ...picks, stack: [...next] });
          }}
        />
        {poolError || error ? (
          <p className="mt-2 t-body text-warn" role="status">
            {poolError ?? error}
          </p>
        ) : null}
        </div>
      </section>

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList>
          <TabsTrigger value="yours">Yours</TabsTrigger>
          <TabsTrigger value="sim">Sim 150</TabsTrigger>
        </TabsList>
        <TabsContent value="yours" className="flex flex-col gap-3 pt-3">
          {yours.length === 0 ? (
            <p className="t-body text-muted-foreground">No user lineups yet.</p>
          ) : (
            yours.map((lu) => (
              <LineupCard
                key={lu.lineup_id}
                lineup={asDfs(lu)}
                teams={yoursTeams}
                positions={Object.fromEntries(lu.players.map((p) => [p.name.toLowerCase(), p.position]))}
                selected={selected.has(lu.lineup_id)}
                onToggle={() =>
                  setSelected((prev) => {
                    const next = new Set(prev);
                    if (next.has(lu.lineup_id)) next.delete(lu.lineup_id);
                    else next.add(lu.lineup_id);
                    return next;
                  })
                }
                slate={slate}
                names={salaryNames}
                ownershipSum={lu.ownership_sum}
                projLabel={controls.points === "dk" ? "Proj" : POINT_SOURCE_LABEL[controls.points]}
                guardrailPills={lineupGuardrailPills(lu)}
              />
            ))
          )}
        </TabsContent>
        <TabsContent value="sim" className="flex flex-col gap-3 pt-3">
          {simLineups.length === 0 ? (
            <p className="t-body text-muted-foreground">No simulated lineups for this slate yet.</p>
          ) : (
            simLineups.map((lu) => (
              <div key={lu.lineup_id} className="flex flex-col gap-2">
                <LineupCard lineup={lu} teams={teams} positions={positions} slate={slate} names={salaryNames} />
                <Button type="button" size="sm" variant="outline" onClick={() => startFrom(lu)}>
                  Start from this lineup
                </Button>
              </div>
            ))
          )}
        </TabsContent>
      </Tabs>
    </div>
  );
}
