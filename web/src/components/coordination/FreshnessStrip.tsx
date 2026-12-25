import { Timer } from "lucide-react";
import { ageLabel, freshnessTone, limitMinutes, staleKinds, type FreshnessTone } from "@/lib/freshness";
import type { FreshnessSnapshot } from "@/lib/queries/coordination";
import { cn } from "@/lib/utils";

const TONE_CLASS: Record<FreshnessTone, string> = {
  fresh: "border-edge-pos text-edge-pos",
  warn: "border-warn text-warn",
  stale: "border-edge-neg text-edge-neg",
};

export function FreshnessStrip({ snapshot }: { snapshot: FreshnessSnapshot }) {
  if (snapshot.missing) {
    return (
      <p className="t-caption text-warn" role="status">
        Freshness view is missing. Run the database migration before trusting a card.
      </p>
    );
  }
  return (
    <ul className="flex flex-wrap gap-2" aria-label="Input freshness">
      {snapshot.rows.map((row) => {
        const limit = limitMinutes(row.kind, snapshot.gameDay);
        const tone = freshnessTone(row.ageMin, limit);
        return (
          <li key={row.kind}>
            <span
              className={cn(
                "inline-flex h-11 items-center gap-1.5 rounded-md border px-3 t-caption font-semibold",
                TONE_CLASS[tone],
              )}
              title={limit == null ? row.kind : `Limit ${limit} minutes`}
            >
              <Timer size={14} strokeWidth={1.5} aria-hidden />
              <span className="capitalize">{row.kind.replace("_", " ")}</span>
              <span className="tnum">{ageLabel(row.ageMin)}</span>
            </span>
          </li>
        );
      })}
    </ul>
  );
}

export function StaleBanner({ snapshot }: { snapshot: FreshnessSnapshot }) {
  const stale = snapshot.missing
    ? ["freshness view"]
    : staleKinds(
        snapshot.rows.map((row) => ({ kind: row.kind, ageMin: row.ageMin })),
        snapshot.gameDay,
      );
  if (!stale.length) return null;
  return (
    <p
      className="min-h-11 rounded-md border border-warn bg-warn-tint px-3 py-2 t-body text-warn"
      role="status"
    >
      STALE — do not act. {stale.map((kind) => {
        const age = snapshot.rows.find((row) => row.kind === kind)?.ageMin;
        const limit = limitMinutes(kind, snapshot.gameDay);
        return limit == null ? kind : `${kind.replaceAll("_", " ")}: ${ageLabel(age ?? null)} (limit ${limit}m)`;
      }).join(", ")}.
    </p>
  );
}
