import Link from "next/link";
import type { AuditEvent } from "@/lib/queries/coordination";

function side(value: unknown): string {
  if (value == null) return "—";
  if (typeof value === "object") {
    const row = value as { status?: string; reason?: string; payload?: { pick_label?: string; names?: string[] } };
    const label = row.payload?.pick_label ?? row.payload?.names?.join(", ");
    return [row.status, label, row.reason].filter(Boolean).join(" · ") || "updated";
  }
  return String(value);
}

export function EventTimeline({ events }: { events: AuditEvent[] }) {
  if (!events.length) {
    return <p className="t-body text-muted-foreground">No conclusion changes for this filter.</p>;
  }
  return (
    <ol className="flex flex-col" aria-label="Conclusion changes">
      {events.map((event) => (
        <li key={event.id} className="flex min-h-12 flex-col gap-1 border-t border-border-soft py-3">
          <p className="t-body">{event.reason ?? "Conclusion changed."}</p>
          <p className="t-caption text-muted-foreground tnum">
            {side(event.before)} → {side(event.after)}
          </p>
          <p className="t-caption text-muted-foreground">
            {event.actor} · {event.type}
            {event.gameId ? ` · ${event.gameId}` : ""}
            {event.playerId ? ` · ${event.playerId}` : ""}
          </p>
          {event.debateId && <Link className="t-caption underline" href={`/debate/${event.debateId}`}>Debate transcript</Link>}
          {!!event.sources?.length && (
            <details className="t-caption wrap-anywhere">
              <summary>Source data</summary>
              {event.sources.map((source, i) => (
                <p key={i}>{typeof source === "string" ? source : JSON.stringify(source)}</p>
              ))}
            </details>
          )}
        </li>
      ))}
    </ol>
  );
}
