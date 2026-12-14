import { render, screen, within } from "@testing-library/react";
import { PageActionsProvider } from "@/components/shell/PageActions";
import { fixture, fixtureChecks, fixtureVerdicts, NO_SCOREBOARD, NO_TRACK } from "@/test/fixture";
import { sortVerdicts } from "@/lib/queries/verdicts";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/week/1",
  useSearchParams: () => new URLSearchParams(),
  notFound: () => {
    throw new Error("notFound");
  },
}));

const runId = fixture.run.run_id;
const run = {
  run_id: runId,
  season: 2026,
  week: 1,
  created_at: new Date("2026-09-04T16:00:00Z"),
  draws_per_game: fixture.run.draws,
  git_sha: "5823f735",
};

vi.mock("@/lib/queries/runs", async (importOriginal) => {
  const orig = await importOriginal<typeof import("@/lib/queries/runs")>();
  return {
    ...orig,
    weeksWithRuns: async () => [{ week: 1, newest_run_id: runId, created_at: run.created_at, runs: 1 }],
    weeksWithSchedule: async () => [1],
    runsForWeek: async () => [{ ...run, n_games: 16, n_player_games: 16, draws_pruned: false }],
    slateGameCount: async () => 16,
    newerRunExists: () => false,
  };
});
vi.mock("@/lib/queries/verdicts", async (importOriginal) => {
  const orig = await importOriginal<typeof import("@/lib/queries/verdicts")>();
  const { fixtureVerdicts: v } = await import("@/test/fixture");
  return {
    ...orig,
    verdictsForRun: async () => orig.sortVerdicts(v()),
  };
});
vi.mock("@/lib/queries/board", async (importOriginal) => {
  const orig = await importOriginal<typeof import("@/lib/queries/board")>();
  const { fixtureRows: rows } = await import("@/test/fixture");
  return {
    ...orig,
    boardRows: async () => orig.sortBoardRows(rows()),
    scheduleRows: async () => [],
  };
});
vi.mock("@/lib/queries/checks", async (importOriginal) => {
  const orig = await importOriginal<typeof import("@/lib/queries/checks")>();
  return {
    ...orig,
    checksForRun: async () => new Map(Object.entries(fixtureChecks())),
  };
});
vi.mock("@/lib/queries/results", () => ({
  trackRecord: async () => NO_TRACK,
  weekScoreboard: async () => NO_SCOREBOARD,
}));
vi.mock("@/lib/queries/players", () => ({
  topPlayersByGame: async () => ({}),
}));
vi.mock("@/lib/queries/game-detail", () => ({
  gameDetail: async () => ({ grid: null, lineHistory: [], correlations: [] }),
}));
vi.mock("@/lib/queries/coordination", () => ({
  freshnessSnapshot: async () => ({ missing: false, gameDay: false, rows: [] }),
}));
vi.mock("@/lib/queries/team-inputs", async (importOriginal) => {
  const orig = await importOriginal<typeof import("@/lib/queries/team-inputs")>();
  return { ...orig, teamInputsForRun: async () => ({}) };
});

import WeekPage from "@/app/week/[n]/page";

const WARN = [
  "2026_01_ARI_LAC",
  "2026_01_BAL_IND",
  "2026_01_DAL_NYG",
  "2026_01_MIA_LV",
  "2026_01_NYJ_TEN",
];

async function renderWeek(view?: string) {
  return render(
    <PageActionsProvider>
      {await WeekPage({
        params: Promise.resolve({ n: "1" }),
        searchParams: Promise.resolve(view ? { view } : {}),
      })}
    </PageActionsProvider>,
  );
}

describe("WeekPage", () => {
  it("renders 16 VerdictCards sorted by kickoff asc and five warn games", async () => {
    await renderWeek();
    const cards = screen.getAllByRole("article");
    expect(cards).toHaveLength(16);
    const expected = sortVerdicts(fixtureVerdicts()).map((v) => v.game_id);
    expect(cards.map((c) => c.getAttribute("data-game"))).toEqual(expected);
    expect(screen.queryByRole("region", { name: "Week summary" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Checks" })).not.toBeInTheDocument();
    for (const id of WARN) {
      expect(document.querySelector(`[data-game="${id}"]`)).toHaveAttribute("data-status", "warn");
    }
    expect(document.querySelectorAll("article[data-status=warn]")).toHaveLength(5);
  });

  it("table view has 16 rows and tiles 16 / 11 / 13 / No graded weeks yet", async () => {
    await renderWeek("table");
    expect(document.querySelector("[data-view=table]")).toBeTruthy();
    const tiles = within(screen.getByRole("list", { name: "Week summary tiles" })).getAllByRole("listitem");
    expect(tiles).toHaveLength(4);
    expect(tiles[0]).toHaveTextContent("16");
    expect(tiles[1]).toHaveTextContent("11");
    expect(tiles[2]).toHaveTextContent("13");
    expect(tiles[3]).toHaveTextContent("No graded weeks yet");
    expect(screen.getByRole("region", { name: "Edge table" }).querySelectorAll("tbody tr[data-game]")).toHaveLength(16);
  });
});
