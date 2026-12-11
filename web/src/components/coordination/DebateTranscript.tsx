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
        <p className="t-body font-semibold">Transcript closed.</p>
      )}
    </div>
  );
}
