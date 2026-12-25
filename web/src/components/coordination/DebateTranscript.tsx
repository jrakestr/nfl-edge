import type { DebateMessage } from "@/lib/queries/coordination";

export function DebateTranscript({
  messages,
  verdict,
}: {
  messages: DebateMessage[];
  verdict: string | null;
}) {
  if (!messages.length) {
    return (
      <p className="t-body text-muted-foreground" role="status">
        {verdict ?? "No debate messages for this id."}
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-4">
      <ol className="flex flex-col gap-3">
        {messages.map((message, index) => {
          const marker = index === 0 || messages[index - 1]?.round !== message.round;
          return (
            <li key={message.id} className="flex flex-col gap-1">
              {marker ? <p className="t-colhead text-muted-foreground">Round {message.round}</p> : null}
              <article className="card p-4">
                <p className="t-caption text-muted-foreground">
                  {message.agent} · {message.claimType}
                  {message.confidence != null ? ` · ${Math.round(message.confidence * 100)}%` : ""}
                </p>
                <p className="t-body mt-1">{message.content}</p>
                {Array.isArray(message.basis) && message.basis.length > 0 && (
                  <details className="mt-2 t-caption wrap-anywhere">
                    <summary>Evidence ({message.basis.length})</summary>
                    {message.basis.map((row, i) => {
                      const b = (row && typeof row === "object" ? row : {}) as { dataset_id?: unknown; source_url?: unknown };
                      return <p key={i}>{String(b.dataset_id ?? "Unknown")} · {String(b.source_url ?? "")}</p>;
                    })}
                  </details>
                )}
              </article>
            </li>
          );
        })}
      </ol>
      {verdict ? (
        <p className="rounded-md border border-warn bg-warn-tint px-3 py-2 t-body text-warn" role="status">
          {verdict}
        </p>
      ) : (
        <p className="t-body font-semibold">No recorded decision.</p>
      )}
    </div>
  );
}
