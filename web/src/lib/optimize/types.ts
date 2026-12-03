import { OPTIMIZER_V2_ENABLED } from "@/lib/config";

export type OptPos = "QB" | "RB" | "WR" | "TE" | "DST";

export type OptPlayer = {
  player_id?: string;
  player_dk_id: string;
  name: string;
  position: OptPos;
  team: string;
  opponent: string | null;
  salary: number;
  proj: number;
  /** Sim mean (fpts_dk_mean). p25/p90 describe this center, not `proj`, when the point source is not "dk". */
  simProj?: number | null;
  value: number;
  proj_own: number | null;
  p25: number | null;
  p90: number | null;
  game_id?: string | null;
  gameday?: string | null;
  gametime?: string | null;
  location?: string | null;
  roof?: string | null;
  homeAway?: "home" | "away" | null;
  marketTotal?: number | null;
  marketSpread?: number | null;
  marketLineIsFair?: boolean;
  kickoffWindow?: "early" | "afternoon" | "primetime" | null;
  elevated?: boolean;
  elevatedReason?: string | null;
  depthAsOf?: string | null;
};

export type FlexPos = "RB" | "WR" | "TE";

export type FlexEligible = { RB: boolean; WR: boolean; TE: boolean };

export type PosBound = { min: number; max: number };

export const DEFAULT_FLEX: FlexEligible = { RB: true, WR: true, TE: true };

export const DEFAULT_POS_BOUNDS: Record<FlexPos, PosBound> = {
  RB: { min: 2, max: 3 },
  WR: { min: 3, max: 4 },
  TE: { min: 1, max: 2 },
};

export type ConstructionId = "cash" | "single" | "mass";

/** Which number the web optimizer treats as a player's points. */
export type PointSource = "dk" | "blend" | "ngs" | "fp" | "adjusted" | "yours";

export type GameScriptKind = "shootout" | "control" | "grind" | "fade";

export type ShowdownScriptKind = "shootout" | "home_control" | "away_control" | "defensive";

export type ScriptMode = "smart" | "hard" | "soft";

export type GameStance = {
  gameId: string;
  script: GameScriptKind;
  team?: string | null;
  /** Optional per-card Hard/Soft override; undefined follows `SolveControls.scriptMode`. */
  hard?: boolean;
};

export type SolveControls = {
  construction: ConstructionId;
  /** DK pts keeps the sim objective. Any other source uses that number as the points. */
  points: PointSource;
  minPlayerDiff: number;
  lineups: number;
  salaryCap: number;
  minSalary: number;
  maxExposure: number;
  stackN: number;
  bringBack: number;
  maxPerTeam: number;
  randomness: number;
  noQbVsDst: boolean;
  /** Block RB + opposing DST in Classic lineups. */
  noRbVsDst?: boolean;
  /** Cap total players from any single game (Classic). */
  maxPerGame?: number | null;
  /** Cap total lineup projected ownership in percentage points (e.g. 125 = 125%). */
  maxLineupOwn?: number | null;
  /** Upside-vs-ownership leverage weight (>= 0). */
  leverageWeight?: number;
  /** Linear stack/QB-anchored correlation weight from sim player_correlations (>= 0). */
  corrWeight?: number;
  flexEligible: FlexEligible;
  posBounds?: Partial<Record<FlexPos, PosBound>>;
  locks: string[];
  excludes: string[];
  stackIds: string[];
  requireStack: boolean;
  /** Global Hard/Soft script mode (smart = shootout Hard, control/grind/fade Soft). */
  scriptMode?: ScriptMode;
  /** Per-game hand-built script stances for Classic slates. */
  gameScripts?: GameStance[];
  /** Single-game script stance for Showdown slates. */
  showdownScript?: ShowdownScriptKind | null;
};

export const DEFAULT_CLASSIC: SolveControls = {
  construction: "mass",
  points: "dk",
  minPlayerDiff: 3,
  lineups: 1,
  salaryCap: 50000,
  minSalary: 49200,
  maxExposure: 100,
  stackN: 0,
  bringBack: 0,
  maxPerTeam: 4,
  randomness: 0,
  noQbVsDst: true,
  noRbVsDst: OPTIMIZER_V2_ENABLED,
  flexEligible: { ...DEFAULT_FLEX },
  locks: [],
  excludes: [],
  stackIds: [],
  requireStack: true,
};

export const DEFAULT_SHOWDOWN: SolveControls = {
  ...DEFAULT_CLASSIC,
  minSalary: 0,
  stackN: 0,
  bringBack: 0,
  noQbVsDst: false,
  noRbVsDst: false,
  maxPerTeam: 5,
};

export type SolvedPlayer = {
  slot: string;
  name: string;
  dk_id: string;
  team: string;
  position: string;
  proj_own: number | null;
};

export type SolvedLineup = {
  lineup_id: string;
  salary_used: number;
  proj_fpts: number;
  ownership_sum: number | null;
  stack: string | null;
  players: SolvedPlayer[];
};
