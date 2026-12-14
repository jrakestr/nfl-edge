import type { CardItem } from "@/lib/queries/coordination";
import { pct } from "@/lib/edge";
import { shortStamp } from "@/lib/format";

const labels: Record<string, string> = {
  current: "Current inputs", elo: "Team Elo", elo_updates: "Elo updates",
  projections: "Player projections", results: "Graded bets", residuals: "Projection errors",
  jev: "Jev history", chalk: "Chalk history", fp: "FantasyPros", clv: "CLV",
};

function describe(value: unknown): string {
  if (value == null) return "—";
  if (typeof value === "number") return value.toLocaleString("en-US", { maximumFractionDigits: 3 });
  if (Array.isArray(value)) return value.map(describe).join("; ");
  if (typeof value !== "object") return String(value);
  return Object.entries(value)
    .filter(([key]) => key !== "source_url")
    .map(([key, v]) => `${labels[key] ?? key.replaceAll("_", " ")}: ${describe(v)}`)
    .join(" / ");
}

export function CardEvidence({ item }: { item: CardItem }) {
  const evidence = item.basis.evidence;
  const groups = evidence && typeof evidence === "object" && !Array.isArray(evidence)
    ? Object.entries(evidence).filter(([key]) => key in labels)
    : [];
  return (
    <details className="t-caption">
      <summary className="cursor-pointer font-semibold">Evidence and run</summary>
      <div className="mt-2 space-y-2 rounded-md bg-muted p-3 wrap-anywhere">
        <p>Run {item.runId ?? "unavailable"} / Saved {shortStamp(item.createdAt)} ET
          {item.confidence != null && ` / Confidence ${pct(item.confidence)}`}</p>
        {!groups.length && <p>No evidence pack recorded.</p>}
        {groups.map(([key, value]) => {
          const rows = Array.isArray(value) ? value : value == null ? [] : [value];
          return (
            <details key={key}>
              <summary className="cursor-pointer">{labels[key]} ({rows.length})</summary>
              <ul className="divide-y divide-border-soft">
                {rows.map((row, i) => <li className="py-1" key={i}>{describe(row)}</li>)}
              </ul>
            </details>
          );
        })}
      </div>
    </details>
  );
}
