"use client";

import dynamic from "next/dynamic";
import { useState, type ReactNode } from "react";
import type { DrawerPlayer } from "@/lib/queries/players";
import type { TeamInput } from "@/lib/team-input";
import type { BoardRow, GameChecks, GameDetail, VerdictPayload } from "@/lib/types";
import { useGameDrawerData, useGameOpen, useOpenGameParam } from "./useGameOpen";

const GameDrawer = dynamic(() => import("./GameDrawer").then((m) => m.GameDrawer));

/**
 * Owns drawer open/close. The server passes the props for the game in `?game=` on load;
 * any other game opened later is fetched, so the board itself never re-renders.
 */
export function GameOpenShell({
  openId,
  row,
  verdict,
  checks,
  players = [],
  detail = null,
  runCreatedAt,
  runId,
  teamInputs = {},
  scheduleOnly = false,
  children,
}: {
  openId: string | null;
  row: BoardRow | null;
  verdict: VerdictPayload | null;
  checks: GameChecks | null;
  players?: DrawerPlayer[];
  detail?: GameDetail | null;
  runCreatedAt?: string | null;
  runId?: string | null;
  teamInputs?: Record<string, TeamInput>;
  scheduleOnly?: boolean;
  children: ReactNode;
}) {
  const setGame = useGameOpen();
  const urlId = useOpenGameParam();
  const fromServer = urlId != null && urlId === openId;
  const fetched = useGameDrawerData(urlId, scheduleOnly ? null : runId, fromServer);
  const data = fromServer
    ? { row, verdict, checks, players, detail, teamInputs }
    : (fetched ?? null);
  const open = urlId != null && data?.row != null;
  const [mounted, setMounted] = useState(open);
  if (open && !mounted) setMounted(true);
  return (
    <>
      {children}
      {mounted ? (
        <GameDrawer
          row={data?.row ?? null}
          verdict={data?.verdict ?? null}
          checks={data?.checks ?? null}
          players={data?.players ?? []}
          detail={data?.detail ?? null}
          runCreatedAt={runCreatedAt}
          runId={runId}
          teamInputs={data?.teamInputs ?? {}}
          scheduleOnly={scheduleOnly}
          open={open}
          onOpenChange={(o) => {
            if (!o) setGame(null);
          }}
        />
      ) : null}
    </>
  );
}
