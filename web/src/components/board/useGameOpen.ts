"use client";

import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import type { GameDrawerData } from "@/app/api/game-detail/route";
import type { GameDetail } from "@/lib/types";

/**
 * Bind the open game to `?game=`. Uses history.replaceState, which Next syncs into
 * useSearchParams, so opening a game does not re-render the server page.
 */
export function useGameOpen() {
  return useCallback((id: string | null) => {
    const p = new URLSearchParams(window.location.search);
    if (id) p.set("game", id);
    else p.delete("game");
    const qs = p.toString();
    window.history.replaceState(null, "", `${window.location.pathname}${qs ? `?${qs}` : ""}`);
  }, []);
}

/** The game id currently in `?game=`. */
export function useOpenGameParam(): string | null {
  return useSearchParams().get("game");
}

type Fetched<T> = { key: string; data: T | null };

function useFetched<T>(key: string | null, url: string | null): T | null | undefined {
  const [state, setState] = useState<Fetched<T> | null>(null);
  useEffect(() => {
    if (!key || !url) return;
    let live = true;
    fetch(url)
      .then((res) => (res.ok ? (res.json() as Promise<T>) : null))
      .catch(() => null)
      .then((data) => {
        if (live) setState({ key, data });
      });
    return () => {
      live = false;
    };
  }, [key, url]);
  if (!key) return null;
  return state?.key === key ? state.data : undefined;
}

/**
 * Score grid / line history / correlations for the open game. `initial` is what the server
 * rendered for `?game=` on load; any other game is fetched. Undefined while loading.
 */
export function useGameDetail(
  gameId: string | null,
  runId: string | null | undefined,
  initial: { id: string | null; detail: GameDetail | null },
): GameDetail | null | undefined {
  const needFetch = gameId != null && gameId !== initial.id && Boolean(runId);
  const key = needFetch ? `${runId}:${gameId}` : null;
  const url = needFetch
    ? `/api/game-detail?${new URLSearchParams({ game_id: gameId!, run_id: runId!, parts: "detail" }).toString()}`
    : null;
  const fetched = useFetched<{ detail: GameDetail | null }>(key, url);
  if (!gameId) return null;
  if (gameId === initial.id) return initial.detail;
  if (!runId) return null;
  return fetched === undefined ? undefined : (fetched?.detail ?? null);
}

/** Full drawer payload for a game the server did not render. Undefined while loading. */
export function useGameDrawerData(
  gameId: string | null,
  runId: string | null | undefined,
  skip: boolean,
): GameDrawerData | null | undefined {
  const needFetch = gameId != null && !skip;
  const key = needFetch ? `${runId ?? "schedule"}:${gameId}` : null;
  const qs = new URLSearchParams(gameId ? { game_id: gameId } : {});
  if (runId) qs.set("run_id", runId);
  const url = needFetch ? `/api/game-detail?${qs.toString()}` : null;
  return useFetched<GameDrawerData>(key, url);
}
