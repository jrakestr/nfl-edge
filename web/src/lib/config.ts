/** Season the app opens on; `?season=` overrides. */
export const CURRENT_SEASON = 2026;

/** Fallback week when no schedule week is open and no run exists. */
export const DEFAULT_WEEK = 1;

/** Sidebar collapse; `"1"` = collapsed 64px rail. */
export const SIDEBAR_COLLAPSED_KEY = "nfl-edge.sidebarCollapsed";

/** Theme: `"light"` | `"dark"`; unset follows `prefers-color-scheme`. */
export const THEME_KEY = "nfl-edge.theme";

/** Inline `<head>` script — sets `data-theme` before first paint when a choice is stored. */
export const THEME_BOOT = `(function(){try{var t=localStorage.getItem("${THEME_KEY}");if(t==="light"||t==="dark")document.documentElement.setAttribute("data-theme",t);}catch(e){}})();`;

export const NAV_GROUPS = ["Board", "DFS", "Grade", "League", "Run"] as const;

export const NAV = [
  { href: "/week", label: "Edge board", match: /^\/week(?:\/\d+)?$/, icon: "board", group: "Board" },
  { href: "/games", label: "Games", match: /^\/games|\/week\/\d+\/games/, icon: "games", group: "Board" },
  { href: "/players", label: "Players", match: /^\/players|\/week\/\d+\/players/, icon: "players", group: "Board" },
  { href: "/props", label: "Props", match: /^\/props/, icon: "props", group: "Board" },
  { href: "/optimize", label: "Optimize", match: /^\/optimize|\/week\/\d+\/optimize/, icon: "optimize", group: "DFS" },
  { href: "/lineups", label: "Lineups", match: /^\/lineups|\/dfs\/(?![^/]+\/[^/]+\/review)/, icon: "lineups", group: "DFS" },
  { href: "/research", label: "Research Lab", match: /^\/research/, icon: "research", group: "DFS" },
  { href: "/review", label: "Slate review", match: /^\/review|\/week\/\d+\/dfs\/[^/]+\/[^/]+\/review/, icon: "review", group: "DFS" },
  { href: "/history", label: "Contest history", match: /^\/history/, icon: "history", group: "DFS" },
  { href: "/grading", label: "Grading", match: /^\/grading/, icon: "grading", group: "Grade" },
  { href: "/card", label: "Card", match: /^\/card/, icon: "card", group: "Grade" },
  { href: "/audit", label: "Audit", match: /^\/audit/, icon: "audit", group: "Grade" },
  { href: "/week/1/claims", label: "Claims", match: /\/week\/\d+\/claims/, icon: "claims", group: "Grade" },
  { href: "/league", label: "LOC league", match: /^\/league/, icon: "league", group: "League" },
  { href: "/workflow", label: "Workflow", match: /^\/workflow/, icon: "workflow", group: "Run" },
] as const;

/** REG weeks offered by the shell week switcher on week-scoped pages. */
export const REG_WEEKS = 18;

/** Feature flag for Optimizer v2 strategic controls; set NEXT_PUBLIC_OPTIMIZER_V2=0 to revert without redeploy. */
export function isOptimizerV2Enabled(): boolean {
  return process.env.NEXT_PUBLIC_OPTIMIZER_V2 !== "0";
}

export const OPTIMIZER_V2_ENABLED = isOptimizerV2Enabled();
