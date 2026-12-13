"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useWindowVirtualizer } from "@tanstack/react-virtual";
import { exportSelectedLineups } from "@/lib/actions/dfs-export";
import { uploadFilename } from "@/lib/dfs-upload";
import type { CorrPair, DfsExposure, DfsLineup } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { ExposureBar } from "./ExposureBar";
import { LineupCard, stacksFromPlayers } from "./LineupCard";
import { StackChip } from "./StackChip";
import { SlateSelector } from "@/components/shell/SlateSelector";
import { fallbackNotice } from "@/lib/slate";
import { settingsLabels, type DfsBuildSettings } from "@/lib/dfs-settings";
import { lineupActual, type LineupActual } from "@/lib/lineup-actuals";
import { CONSTRUCTION_LABEL, type ConstructionId } from "@/lib/optimize/construction";
import type { DkActual } from "@/lib/queries/dfs";
import { MetricLabel } from "@/lib/icons";

type SortKey = "proj" | "win" | "roi" | "actual";

function actualFor(lineup: DfsLineup, byDkId: Record<string, DkActual>): LineupActual {
  return lineupActual(
    lineup.players.map((p) => {
      const row = p.dk_id ? byDkId[p.dk_id] : undefined;
      return {
        dkId: p.dk_id ?? null,
        playerId: row?.playerId ?? null,
        actual:
          row?.state != null
            ? { pts: row.pts, state: row.state, secsRemaining: row.secsRemaining }
            : null,
      };
    }),
    lineup.proj_fpts,
  );
}

function actualRank(lineup: DfsLineup, byDkId: Record<string, DkActual>): number {
  const actual = actualFor(lineup, byDkId);
  if (actual.incomplete) return Number.NEGATIVE_INFINITY;
  return actual.total ?? actual.soFar ?? Number.NEGATIVE_INFINITY;
}

/** Pre-0018 rows kept the shifted parse in own_ours and never wrote own_field_sim. */
export function recomputedExposure(rows: DfsExposure[]): DfsExposure[] {
  return rows.filter((r) => r.own_field_sim != null);
}

/**
 * True when the sim's field was our own lineups: Sim. Own% equals our exposure
 * on more than 90% of rostered players. Mirrors parse.field_is_self in Python.
 */
export function isSelfField(rows: DfsExposure[]): boolean {
  const judged = rows.filter((r) => (r.own_ours ?? 0) > 0 && r.own_field_sim != null);
  if (judged.length === 0) return false;
  const hits = judged.filter(
    (r) => Math.abs((r.own_field_sim ?? 0) - (r.own_ours ?? 0)) <= 0.001,
  ).length;
  return hits / judged.length > 0.9;
}

function salaryBars(lineups: DfsLineup[]): { label: string; n: number }[] {
  const buckets = [
    { label: "≤48k", lo: 0, hi: 48000 },
    { label: "48–49k", lo: 48000, hi: 49000 },
    { label: "49–50k", lo: 49000, hi: 50001 },
  ];
  return buckets.map((b) => ({
    label: b.label,
    n: lineups.filter((l) => l.salary_used != null && l.salary_used >= b.lo && l.salary_used < b.hi).length,
  }));
}

/** A short list renders every card. A long one keeps only the cards in view, measured as they land. */
function LineupWindow({
  lineups,
  card,
}: {
  lineups: DfsLineup[];
  card: (lineup: DfsLineup) => ReactNode;
}) {
  const virtual = lineups.length > 12;
  const listRef = useRef<HTMLDivElement>(null);
  const [scrollMargin, setScrollMargin] = useState(0);
  useLayoutEffect(() => {
    if (virtual) setScrollMargin(listRef.current?.offsetTop ?? 0);
  }, [virtual, lineups.length]);
  const virtualizer = useWindowVirtualizer({
    count: virtual ? lineups.length : 0,
    estimateSize: () => 172,
    overscan: 4,
    scrollMargin,
    enabled: virtual,
  });
  if (!virtual) {
    return (
      <div className="flex flex-col gap-3">
        {lineups.map((lu) => (
          <div key={lu.lineup_id}>{card(lu)}</div>
        ))}
      </div>
    );
  }
  const items = virtualizer.getVirtualItems();
  const padTop = items.length > 0 ? items[0]!.start - scrollMargin : 0;
  const padBottom = items.length > 0 ? virtualizer.getTotalSize() - items[items.length - 1]!.end : 0;
  return (
    <div ref={listRef}>
      {padTop > 0 ? <div aria-hidden style={{ height: padTop }} /> : null}
      {items.map((item) => {
        const lu = lineups[item.index]!;
        return (
          <div key={lu.lineup_id} ref={virtualizer.measureElement} data-index={item.index} className="pb-3">
            {card(lu)}
          </div>
        );
      })}
      {padBottom > 0 ? <div aria-hidden style={{ height: padBottom }} /> : null}
    </div>
  );
}

export function LineupReview({
  week,
  site,
  slate,
  runId = null,
  slateId = "",
  lineups = [],
  exposure = [],
  teams = {},
  positions = {},
  correlations = [],
  staleDkIds,
  buildInProgress = false,
  slates = [],
  fallbackFrom,
  settings = null,
  actuals = {},
  actualsUpdatedAt = null,
  actualsStale = false,
  salaryNames = [],
}: {
  week: string;
  site: string;
  slate: string;
  runId?: string | null;
  slateId?: string;
  lineups?: DfsLineup[];
  exposure?: DfsExposure[];
  teams?: Record<string, string>;
  positions?: Record<string, string>;
  correlations?: CorrPair[];
  staleDkIds?: Set<string>;
  buildInProgress?: boolean;
  slates?: string[];
  fallbackFrom?: string | null;
  settings?: DfsBuildSettings | null;
  actuals?: Record<string, DkActual>;
  actualsUpdatedAt?: string | null;
  actualsStale?: boolean;
  /** DraftKings names for the week, so a last name shared on the slate is not shortened. */
  salaryNames?: string[];
}) {
  const router = useRouter();
  const namePool = useMemo(
    () => [...salaryNames, ...lineups.flatMap((l) => l.players.map((p) => p.name))],
    [salaryNames, lineups],
  );
  const present = useMemo(() => {
    const have = new Set(lineups.map((l) => l.construction ?? "mass"));
    return (["cash", "single", "mass"] as const).filter((id) => have.has(id));
  }, [lineups]);
  const [method, setMethod] = useState<ConstructionId>(
    present.includes("mass") ? "mass" : (present[0] ?? "mass"),
  );
  const [sort, setSort] = useState<SortKey>("win");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const siteKey = "dk";
  const sid = slateId;
  const visible = useMemo(
    () => lineups.filter((l) => (l.construction ?? "mass") === method),
    [lineups, method],
  );
  const allSelected =
    visible.length > 0 && visible.every((l) => selected.has(l.lineup_id));

  function toggleSelectAll() {
    if (allSelected) {
      setSelected(new Set());
    } else {
      setSelected(new Set(visible.map((l) => l.lineup_id)));
    }
  }

  const sorted = useMemo(() => {
    const copy = [...visible];
    copy.sort((a, b) => {
      const av = sort === "proj" ? a.proj_fpts : sort === "actual" ? actualRank(a, actuals) : sort === "win" ? a.sim_win_pct : a.sim_roi;
      const bv = sort === "proj" ? b.proj_fpts : sort === "actual" ? actualRank(b, actuals) : sort === "win" ? b.sim_win_pct : b.sim_roi;
      return (bv ?? -Infinity) - (av ?? -Infinity);
    });
    return copy;
  }, [visible, sort, actuals]);

  const showActuals = Object.keys(actuals).length > 0;
  const anyLive = useMemo(
    () => showActuals && visible.some((lu) => actualFor(lu, actuals).anyLive),
    [showActuals, visible, actuals],
  );
  useEffect(() => {
    if (!anyLive) return;
    const id = setInterval(() => router.refresh(), 60_000);
    return () => clearInterval(id);
  }, [anyLive, router]);

  const stackDist = useMemo(() => {
    const counts = new Map<string, number>();
    for (const lu of visible) {
      for (const s of stacksFromPlayers(lu.players, teams)) {
        const key = `${s.team} ${s.count}`;
        counts.set(key, (counts.get(key) ?? 0) + 1);
      }
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8);
  }, [visible, teams]);

  const hist = salaryBars(visible);
  const histMax = Math.max(1, ...hist.map((h) => h.n));
  const readyExposure = recomputedExposure(exposure);
  const selfField = useMemo(() => isSelfField(readyExposure), [readyExposure]);

  async function onExport() {
    if (!runId || selected.size === 0) return;
    setBusy(true);
    try {
      const csv = await exportSelectedLineups({
        runId,
        site: siteKey,
        slateId: sid,
        lineupIds: [...selected],
      });
      const blob = new Blob([csv], { type: "text/csv" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = uploadFilename(sid, runId, "sim");
      a.click();
      URL.revokeObjectURL(a.href);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <header className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="t-title">
            Week {week} · {site.toUpperCase()} · {slate}
          </h1>
          {buildInProgress ? (
            <p className="t-caption text-warn" role="note">
              Sunday build in progress
            </p>
          ) : null}
          <div className="flex items-center gap-3">
            <Link href={`/week/${week}/dfs/dk/${slate}/review`} className="t-body text-muted-foreground underline-offset-2 hover:underline">
              Slate review
            </Link>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={visible.length === 0 || busy}
              onClick={toggleSelectAll}
            >
              {allSelected ? "Deselect all" : "Select all"}
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={!runId || selected.size === 0 || busy}
              onClick={onExport}
            >
              {selected.size > 0 ? `Export selected (${selected.size})` : "Export selected"}
            </Button>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <SlateSelector week={week} site={siteKey} page="dfs" slate={slate} slates={slates} />
          {fallbackFrom ? <p className="t-caption text-warn">{fallbackNotice(fallbackFrom)}</p> : null}
          {present.length ? (
            <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Construction">
              {present.map((id) => (
                <Button
                  key={id}
                  type="button"
                  size="sm"
                  variant={method === id ? "secondary" : "outline"}
                  onClick={() => {
                    setMethod(id);
                    setSelected(new Set());
                    if (id === "cash") setSort("proj");
                  }}
                >
                  {CONSTRUCTION_LABEL[id]}
                </Button>
              ))}
            </div>
          ) : null}
          <p className="t-caption text-foreground">
            {CONSTRUCTION_LABEL[method]}
            {visible.length ? ` · ${visible.length} lineup${visible.length === 1 ? "" : "s"}` : ""}
          </p>
          {method === "mass" ? (
            <div className="flex flex-wrap gap-1.5">
              {settingsLabels(settings).map((s) => (
                <span key={s} className="rounded-md border border-border px-2 py-1 t-caption">
                  {s}
                </span>
              ))}
            </div>
          ) : null}
        </div>
        {showActuals ? (
          <p className="t-caption" role="status">
            Actuals {actualsStale ? "stale" : "updated"}{" "}
            {actualsUpdatedAt
              ? new Date(actualsUpdatedAt).toLocaleString("en-US", {
                  timeZone: "America/New_York",
                  hour: "numeric",
                  minute: "2-digit",
                })
              : "—"}
            {anyLive ? " · live" : ""}
          </p>
        ) : null}
        {visible.length > 0 ? (
          <div className="flex flex-wrap gap-2">
            {(method === "cash" ? (["proj", "actual"] as const) : (["win", "proj", "actual", "roi"] as const))
              .filter((k) => k !== "actual" || showActuals)
              .map((k) => (
              <Button
                key={k}
                type="button"
                size="sm"
                variant={sort === k ? "secondary" : "outline"}
                onClick={() => setSort(k)}
              >
                {k === "win" ? (
                  <MetricLabel metric="winPct">Win %</MetricLabel>
                ) : k === "proj" ? (
                  <MetricLabel metric="projection">Proj</MetricLabel>
                ) : k === "actual" ? (
                  "Actual"
                ) : (
                  <MetricLabel metric="roi">ROI</MetricLabel>
                )}
              </Button>
            ))}
          </div>
        ) : (
          <p className="t-caption">
            No lineups for this construction yet. Export filename includes run_id when model.dfs_lineups exists.
          </p>
        )}
      </header>

      <div className="flex flex-col gap-4 lg:flex-row">
        <section className="flex min-w-0 flex-[2] flex-col gap-3" aria-label="Lineups">
          {sorted.length === 0 ? (
            <>
              <LineupCard
                slate={slate}
                lineup={{
                  lineup_id: "empty",
                  salary_used: null,
                  stack: null,
                  proj_fpts: null,
                  sim_win_pct: null,
                  sim_roi: null,
                  construction: method,
                  players: [],
                }}
                staleDkIds={staleDkIds}
              />
              <p className="t-caption">No lineups for this slate yet.</p>
            </>
          ) : (
            <LineupWindow
              lineups={sorted}
              card={(lu) => (
                <LineupCard
                  slate={slate}
                  lineup={lu}
                  names={namePool}
                  teams={teams}
                  positions={positions}
                  staleDkIds={staleDkIds}
                  hideSimStats={method === "cash" || selfField}
                  actual={showActuals ? actualFor(lu, actuals) : null}
                  runId={runId}
                  slateId={sid}
                  selected={selected.has(lu.lineup_id)}
                  onToggle={() =>
                    setSelected((prev) => {
                      const next = new Set(prev);
                      if (next.has(lu.lineup_id)) next.delete(lu.lineup_id);
                      else next.add(lu.lineup_id);
                      return next;
                    })
                  }
                />
              )}
            />
          )}
        </section>
        <aside className="flex w-full shrink-0 flex-col gap-4 lg:w-[340px]">
          {method === "mass" ? (
          <section className="card flex flex-col gap-3 p-4">
            <h2 className="t-body font-semibold">
              <MetricLabel metric="ownership">Exposure vs field</MetricLabel>
            </h2>
            {readyExposure.length === 0 ? (
              <>
                <ExposureBar name="—" />
                <p className="t-caption">
                  {exposure.length > 0
                    ? "Exposure not recomputed for this run."
                    : "Sorted by leverage once exposure is written."}
                </p>
              </>
            ) : selfField ? (
              <>
                <p className="t-caption" role="note">
                  The simulated field was our own lineups — rebuild lineups.
                </p>
                {readyExposure.slice(0, 20).map((e) => (
                  <ExposureBar
                    key={e.player_id}
                    name={e.name}
                    mine={e.own_ours}
                    field={e.own_field_sim}
                    fieldProj={e.own_field_proj}
                    hideLeverage
                  />
                ))}
              </>
            ) : (
              readyExposure.slice(0, 20).map((e) => (
                <ExposureBar
                  key={e.player_id}
                  name={e.name}
                  mine={e.own_ours}
                  field={e.own_field_sim}
                  fieldProj={e.own_field_proj}
                />
              ))
            )}
          </section>
          ) : null}
          <section className="card flex flex-col gap-2 p-4">
            <h2 className="t-body font-semibold">
              <MetricLabel metric="stack">Team stacks</MetricLabel>
            </h2>
            {stackDist.length === 0 ? (
              <StackChip />
            ) : (
              stackDist.map(([label, n]) => {
                const [team, count] = label.split(" ");
                return (
                  <div key={label} className="flex items-center justify-between gap-2">
                    <StackChip team={team} count={Number(count)} />
                    <span className="tnum t-caption">{n}</span>
                  </div>
                );
              })
            )}
            {correlations.length > 0 ? (
              <div className="mt-2 flex flex-col gap-1">
                <h3 className="t-caption font-semibold text-foreground">Why these stacks</h3>
                {correlations.map((c) => (
                  <p key={`${c.a}-${c.b}`} className="t-caption">
                    {c.a} / {c.b}{" "}
                    <span className="tnum text-foreground">{c.corr.toFixed(2)}</span>
                  </p>
                ))}
              </div>
            ) : null}
          </section>
          <section className="card p-4">
            <h2 className="t-body font-semibold">
              <MetricLabel metric="salary">Salary used</MetricLabel>
            </h2>
            {visible.length === 0 ? (
              <>
                <div className="mt-2 h-16 rounded-md bg-muted" aria-hidden />
                <p className="mt-2 t-caption">Histogram of salary remaining across the build.</p>
              </>
            ) : (
              <div className="mt-2 flex items-end gap-2" aria-label="Salary histogram">
                {hist.map((h) => (
                  <div key={h.label} className="flex flex-1 flex-col items-center gap-1">
                    <div
                      className="w-full rounded-sm bg-foreground/20"
                      style={{ height: `${Math.max(8, (h.n / histMax) * 64)}px` }}
                    />
                    <span className="t-caption">{h.label}</span>
                    <span className="tnum t-caption">{h.n}</span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
