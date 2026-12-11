import { DebateTranscript } from "@/components/coordination/DebateTranscript";
import { debateThread } from "@/lib/queries/coordination";

export const dynamic = "force-dynamic";

export async function generateMetadata({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return { title: `Debate ${id.slice(0, 8)}` };
}

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const messages = await debateThread(id);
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
          verdict={empty ? "No transcript. An unresolved item stays needs_human." : null}
        />
      )}
    </div>
  );
}
