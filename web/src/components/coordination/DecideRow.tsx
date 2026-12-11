"use client";

import { useState, useTransition } from "react";
import { triggerDecide } from "@/lib/actions/card";
import { Button } from "@/components/ui/button";

export function DecideRow({ id, unlocked }: { id: string; unlocked: boolean }) {
  const [pending, start] = useTransition();
  const [note, setNote] = useState<string | null>(null);
  if (!unlocked) {
    return <span className="t-caption text-muted-foreground">Unlock workflow to decide</span>;
  }
  function go(decision: "keep" | "drop") {
    setNote(null);
    start(async () => {
      const result = await triggerDecide(id, decision);
      setNote(result.ok ? result.message : result.error);
    });
  }
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Button type="button" className="h-11 px-3 t-caption" disabled={pending} onClick={() => go("keep")}>
        Keep
      </Button>
      <Button type="button" className="h-11 px-3 t-caption" disabled={pending} onClick={() => go("drop")}>
        Drop
      </Button>
      {note ? <span className="t-caption">{note}</span> : null}
    </span>
  );
}
