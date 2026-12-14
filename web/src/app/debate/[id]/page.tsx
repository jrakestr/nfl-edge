import { notFound } from "next/navigation";
import { DebateTranscript } from "@/components/coordination/DebateTranscript";
import { cardIdDispatch } from "@/lib/card-dispatch";
import { debateThread, debateVerdict } from "@/lib/queries/coordination";

export const dynamic = "force-dynamic";

export async function generateMetadata({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return { title: `Debate ${id.slice(0, 8)}` };
}

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!cardIdDispatch(id)) notFound();
  const [messages, verdict] = await Promise.all([debateThread(id), debateVerdict(id)]);
  const missing = messages == null;
  const empty = !missing && messages.length === 0;

  return (
    <div className="flex flex-col gap-4">
      <header>
        <h1 className="t-title">Debate</h1>
        <p className="mt-1 t-caption text-muted-foreground tnum">{id}</p>
      </header>
      {missing ? (
        <p className="t-body text-warn" role="status">
          Debate messages are not in this database yet. Apply the coordination migration.
        </p>
      ) : (
        <DebateTranscript
          messages={messages}
          verdict={verdict ?? (empty ? "No transcript. An unresolved item stays needs_human." : "No recorded decision.")}
        />
      )}
    </div>
  );
}
