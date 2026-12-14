import { formatUploadCsv } from "@/lib/dfs-upload";
import { classicForcedInError, flexConstructionError } from "./classic";
import { canonicalSearch } from "@/lib/search-canonical";
import { applySolveControls, classicBaseline, parseSolveControls } from "./controls-url";
import { DEFAULT_CLASSIC, DEFAULT_SHOWDOWN, type OptPlayer, type SolveControls } from "./types";
import { playerObjective, solveClassic, solveShowdown } from "./solve";

vi.mock("./glpk-load", async () => {
  const GLPK = (await import("glpk.js/node")).default;
  const api = await GLPK();
  return { getGlpk: async () => api };
});

function p(
  id: string,
  name: string,
  position: OptPlayer["position"],
  team: string,
  opponent: string,
  salary: number,
  proj: number,
): OptPlayer {
  return {
    player_dk_id: id,
    name,
    position,
    team,
    opponent,
    salary,
    proj,
    value: salary > 0 ? proj / (salary / 1000) : 0,
    proj_own: 0.1,
    p25: proj * 0.7,
    p90: proj * 1.3,
  };
}

/** Two-QB classic pool (~20). DET@NO and KC@LAC. */
const CLASSIC: OptPlayer[] = [
  p("gof", "Jared Goff", "QB", "DET", "NO", 6000, 20.0),
  p("mah", "Patrick Mahomes", "QB", "KC", "LAC", 7500, 22.0),
  p("gib", "Jahmyr Gibbs", "RB", "DET", "NO", 8000, 18.2),
  p("coo", "James Cook", "RB", "BUF", "BAL", 6800, 13.0),
  p("pac", "Isiah Pacheco", "RB", "KC", "LAC", 6400, 12.0),
  p("kam", "Alvin Kamara", "RB", "NO", "DET", 7000, 14.0),
  p("saq", "Saquon Barkley", "RB", "PHI", "DAL", 8200, 19.0),
  p("stb", "Amon-Ra St. Brown", "WR", "DET", "NO", 7800, 17.0),
  p("ola", "Chris Olave", "WR", "NO", "DET", 6200, 13.0),
  p("wor", "Xavier Worthy", "WR", "KC", "LAC", 5400, 11.0),
  p("all", "Keenan Allen", "WR", "LAC", "KC", 7100, 15.0),
  p("sha", "Khalil Shakir", "WR", "BUF", "BAL", 4800, 9.0),
  p("jam", "Jameson Williams", "WR", "DET", "NO", 5200, 10.0),
  p("jef", "Justin Jefferson", "WR", "MIN", "CHI", 8500, 16.0),
  p("lap", "Sam LaPorta", "TE", "DET", "NO", 5500, 12.0),
  p("kel", "Travis Kelce", "TE", "KC", "LAC", 5000, 11.0),
  p("goe", "Dallas Goedert", "TE", "PHI", "DAL", 4300, 8.0),
  p("and", "Mark Andrews", "TE", "BAL", "BUF", 3300, 7.5),
  p("moe", "D.J. Moore", "WR", "CHI", "MIN", 3900, 8.0),
  p("nos", "Saints", "DST", "NO", "DET", 3000, 8.0),
  p("lac", "Chargers", "DST", "LAC", "KC", 2800, 7.0),
  p("buf", "Bills", "DST", "BUF", "BAL", 3200, 9.0),
  p("phi", "Eagles", "DST", "PHI", "DAL", 3100, 8.0),
];

const CLASSIC_CTRL: SolveControls = {
  ...DEFAULT_CLASSIC,
  lineups: 5,
  stackN: 1,
  bringBack: 1,
  locks: ["gib", "stb"],
  excludes: ["jef"],
};

function ids(lu: { players: { dk_id: string }[] }): Set<string> {
  return new Set(lu.players.map((p) => p.dk_id));
}

function posOf(lu: { players: { slot: string; position: string }[] }, slot: string): string {
  return lu.players.find((p) => p.slot === slot)?.position ?? "";
}

describe("construction objective", () => {
  it("Cash uses p25 and ignores mean and ownership", () => {
    const highMean = p("a", "A", "WR", "DET", "NO", 5000, 20);
    const highFloor = { ...highMean, player_dk_id: "b", proj: 12, p25: 11, p90: 13, proj_own: 0.9 };
    const lowFloor = { ...highMean, p25: 4, p90: 30, proj_own: 0.05 };
    const cash: SolveControls = { ...DEFAULT_CLASSIC, construction: "cash" };
    expect(playerObjective(highFloor, cash, "classic")).toBe(11);
    expect(playerObjective(lowFloor, cash, "classic")).toBe(4);
  });

  it("Adjusted points replace the sim floor in Cash and skip the sim ceiling in Single Entry", () => {
    const row = { ...p("a", "A", "WR", "DET", "NO", 5000, 18), p25: 4, p90: 40, proj_own: 0.5 };
    const cash = { ...DEFAULT_CLASSIC, construction: "cash" as const, points: "adjusted" as const };
    const single = { ...DEFAULT_CLASSIC, construction: "single" as const, points: "adjusted" as const };
    expect(playerObjective(row, cash, "classic")).toBe(18);
    expect(playerObjective(row, single, "classic")).toBeCloseTo(18 - 4 * 0.5);
  });
});

describe("classic ILP", () => {
  it("locks two, excludes one, stacks + bring-back, 5 valid DK lineups", async () => {
    const lineups = await solveClassic(CLASSIC, CLASSIC_CTRL);
    expect(lineups).toHaveLength(5);
    for (const lu of lineups) {
      const set = ids(lu);
      expect(set.has("gib")).toBe(true);
      expect(set.has("stb")).toBe(true);
      expect(set.has("jef")).toBe(false);
      expect(lu.players).toHaveLength(9);
      expect(lu.salary_used).toBeGreaterThanOrEqual(49200);
      expect(lu.salary_used).toBeLessThanOrEqual(50000);
      expect(posOf(lu, "QB")).toBe("QB");
      expect(posOf(lu, "DST")).toBe("DST");
      expect(["RB", "WR", "TE"]).toContain(posOf(lu, "FLEX"));
      const qb = lu.players.find((p) => p.slot === "QB")!;
      const wrte = lu.players.filter((p) => p.team === qb.team && (p.position === "WR" || p.position === "TE"));
      expect(wrte.length).toBeGreaterThanOrEqual(1);
      const opp = CLASSIC.find((p) => p.player_dk_id === qb.dk_id)!.opponent;
      const bring = lu.players.filter((p) => p.team === opp && p.position !== "DST");
      expect(bring.length).toBeGreaterThanOrEqual(1);
      expect(lu.players.some((p) => p.position === "DST" && p.team === opp)).toBe(false);
    }
    for (let i = 0; i < lineups.length; i++) {
      for (let j = i + 1; j < lineups.length; j++) {
        const a = ids(lineups[i]!);
        const shared = [...ids(lineups[j]!)].filter((id) => a.has(id)).length;
        expect(shared).toBeLessThanOrEqual(6);
      }
    }
    const csv = formatUploadCsv(lineupsToDfs(lineups));
    for (const lu of lineups) {
      for (const pl of lu.players) expect(csv).toContain(pl.dk_id);
    }
    expect(csv.split("\n")[0]).toBe("QB,RB,RB,WR,WR,WR,TE,FLEX,DST");
    expect(csv).not.toContain("source=user-optimized");
  });

  it("stack, bring-back, and no-QB-vs-DST follow whichever QB is chosen", async () => {
    const det = await solveClassic(CLASSIC, {
      ...DEFAULT_CLASSIC,
      stackN: 1,
      bringBack: 1,
      locks: ["gof"],
      excludes: ["jef"],
    });
    expect(det).toHaveLength(1);
    const detIds = ids(det[0]!);
    expect(detIds.has("gof")).toBe(true);
    expect(
      det[0]!.players.some((pl) => pl.team === "DET" && (pl.position === "WR" || pl.position === "TE")),
    ).toBe(true);
    expect(det[0]!.players.some((pl) => pl.team === "NO" && pl.position !== "DST")).toBe(true);
    expect(det[0]!.players.some((pl) => pl.dk_id === "nos")).toBe(false);

    const kc = await solveClassic(CLASSIC, {
      ...DEFAULT_CLASSIC,
      stackN: 1,
      bringBack: 1,
      locks: ["mah"],
      excludes: ["jef"],
    });
    expect(kc).toHaveLength(1);
    expect(ids(kc[0]!).has("mah")).toBe(true);
    expect(
      kc[0]!.players.some((pl) => pl.team === "KC" && (pl.position === "WR" || pl.position === "TE")),
    ).toBe(true);
    expect(kc[0]!.players.some((pl) => pl.team === "LAC" && pl.position !== "DST")).toBe(true);
    expect(kc[0]!.players.some((pl) => pl.dk_id === "lac")).toBe(false);
  });

  it("TE unchecked forces exactly one TE and FLEX is RB or WR", async () => {
    const lineups = await solveClassic(CLASSIC, {
      ...CLASSIC_CTRL,
      lineups: 3,
      flexEligible: { RB: true, WR: true, TE: false },
    });
    expect(lineups.length).toBeGreaterThanOrEqual(1);
    for (const lu of lineups) {
      const tes = lu.players.filter((pl) => pl.position === "TE");
      expect(tes).toHaveLength(1);
      expect(["RB", "WR"]).toContain(posOf(lu, "FLEX"));
    }
  });

  it("all three FLEX positions checked keeps 2-TE lineups legal", async () => {
    expect(flexConstructionError(CLASSIC_CTRL)).toBeNull();
    const lineups = await solveClassic(CLASSIC, CLASSIC_CTRL);
    expect(lineups).toHaveLength(5);
    for (const lu of lineups) {
      expect(["RB", "WR", "TE"]).toContain(posOf(lu, "FLEX"));
    }
  });
});

describe("flex construction", () => {
  it("names the conflict when bounds cannot make 7 skill players", () => {
    const msg = flexConstructionError({
      ...DEFAULT_CLASSIC,
      flexEligible: { RB: false, WR: false, TE: false },
    });
    expect(msg).toMatch(/FLEX needs 7 skill players/);
    expect(msg).toMatch(/RB 2/);
    expect(msg).toMatch(/WR 3/);
    expect(msg).toMatch(/TE 1/);
  });
});

describe("optimizer control URL", () => {
  it("round-trips flex flags and keeps pick params", () => {
    const next = applySolveControls(
      { ...DEFAULT_CLASSIC, lineups: 5, stackN: 1, flexEligible: { RB: true, WR: true, TE: false } },
      new URLSearchParams("lock=111&run=abc"),
      false,
    );
    expect(next.get("flexTE")).toBe("0");
    expect(next.get("stackN")).toBe("1");
    expect(next.get("lock")).toBe("111");
    expect(next.get("flexRB")).toBeNull();
    const parsed = parseSolveControls(next, false);
    expect(parsed.flexEligible).toEqual({ RB: true, WR: true, TE: false });
    expect(parsed.stackN).toBe(1);
    expect(parsed.requireStack).toBe(true);
  });

  it("writes reqStack=0 only when the stacked group is optional", () => {
    const off = applySolveControls(
      { ...DEFAULT_CLASSIC, requireStack: false },
      new URLSearchParams("run=abc"),
      false,
    );
    expect(off.get("reqStack")).toBe("0");
    expect(parseSolveControls(off, false).requireStack).toBe(false);
    const on = applySolveControls({ ...DEFAULT_CLASSIC }, new URLSearchParams("reqStack=0"), false);
    expect(on.get("reqStack")).toBeNull();
  });

  it.each([
    ["classic baseline", classicBaseline(), false],
    ["classic lineups non-default", { ...classicBaseline(), lineups: 8 }, false],
    ["classic cap", { ...classicBaseline(), salaryCap: 49000 }, false],
    ["classic minSalary", { ...classicBaseline(), minSalary: 40000 }, false],
    ["classic maxExposure", { ...classicBaseline(), maxExposure: 40 }, false],
    ["classic maxPerTeam", { ...classicBaseline(), maxPerTeam: 6 }, false],
    ["classic randomness", { ...classicBaseline(), randomness: 15 }, false],
    ["classic stackN", { ...classicBaseline(), stackN: 2 }, false],
    ["classic bringBack", { ...classicBaseline(), bringBack: 1 }, false],
    ["classic noQbVsDst off", { ...classicBaseline(), noQbVsDst: false }, false],
    ["classic requireStack off", { ...classicBaseline(), requireStack: false }, false],
    ["classic flex RB off", { ...classicBaseline(), flexEligible: { RB: false, WR: true, TE: true } }, false],
    ["classic flex WR off", { ...classicBaseline(), flexEligible: { RB: true, WR: false, TE: true } }, false],
    ["classic flex TE off", { ...classicBaseline(), flexEligible: { RB: true, WR: true, TE: false } }, false],
    ["classic points adjusted", { ...classicBaseline(), points: "adjusted" }, false],
    ["classic points yours", { ...classicBaseline(), points: "yours" }, false],
    ["classic DEFAULT_CLASSIC lineups", { ...classicBaseline(), lineups: DEFAULT_CLASSIC.lineups }, false],
    ["showdown baseline", { ...DEFAULT_SHOWDOWN }, true],
    ["showdown lineups", { ...DEFAULT_SHOWDOWN, lineups: 10 }, true],
    ["showdown minSalary", { ...DEFAULT_SHOWDOWN, minSalary: 48000 }, true],
    ["showdown maxPerTeam", { ...DEFAULT_SHOWDOWN, maxPerTeam: 3 }, true],
    ["showdown noQbVsDst on", { ...DEFAULT_SHOWDOWN, noQbVsDst: true }, true],
    ["showdown requireStack off", { ...DEFAULT_SHOWDOWN, requireStack: false }, true],
    ["showdown flex TE off", { ...DEFAULT_SHOWDOWN, flexEligible: { RB: true, WR: true, TE: false } }, true],
  ] as const)("parse(apply(%s)) equals state", (_label, state, showdown) => {
    const parsed = parseSolveControls(
      applySolveControls(state, new URLSearchParams(), showdown),
      showdown,
    );
    expect(parsed).toEqual(state);
  });

  const NONEMPTY = new URLSearchParams(
    "lineups=8&lock=111&run=abc&cap=49000&games=2026_01_DET_NO&stack=333",
  );

  it("parse(apply(state, non-empty base)) equals state", () => {
    const state = { ...classicBaseline(), lineups: 8, salaryCap: 49000, stackN: 2 };
    expect(parseSolveControls(applySolveControls(state, NONEMPTY, false), false)).toEqual(state);
  });

  it("apply is idempotent on a non-empty base", () => {
    const state = { ...classicBaseline(), lineups: 8, stackN: 2 };
    const once = applySolveControls(state, NONEMPTY, false);
    const twice = applySolveControls(state, once, false);
    expect(once.toString()).toBe(twice.toString());
  });

  it("apply(parse(live), live) matches live canonically when control keys are not last", () => {
    const live = new URLSearchParams("lineups=8&lock=111&run=abc&stackN=2&games=g1");
    const applied = applySolveControls(parseSolveControls(live, false), live, false);
    expect(canonicalSearch(applied)).toBe(canonicalSearch(live));
    expect(applied.get("lock")).toBe("111");
    expect(applied.get("run")).toBe("abc");
    expect(applied.get("games")).toBe("g1");
  });
});

const SHOWDOWN: OptPlayer[] = [
  p("star", "Star", "WR", "SEA", "NE", 10000, 30),
  p("cheap", "Cheap", "QB", "SEA", "NE", 6000, 20),
  p("a", "A", "RB", "SEA", "NE", 8000, 12),
  p("b", "B", "WR", "NE", "SEA", 8000, 11),
  p("c", "C", "TE", "SEA", "NE", 8000, 10),
  p("d", "D", "RB", "NE", "SEA", 8000, 9),
  p("e", "E", "WR", "SEA", "NE", 8000, 8),
];

describe("showdown ILP", () => {
  it("CPT salary is 1.5× so the expensive star cannot captain a 50k lineup", async () => {
    const lineups = await solveShowdown(SHOWDOWN, { ...DEFAULT_SHOWDOWN, salaryCap: 50000, lineups: 1 });
    expect(lineups).toHaveLength(1);
    const cpt = lineups[0]!.players.find((pl) => pl.slot === "CPT")!;
    expect(cpt.dk_id).toBe("cheap");
    expect(cpt.dk_id).not.toBe("star");
    const flexIds = lineups[0]!.players.filter((pl) => pl.slot.startsWith("FLEX")).map((pl) => pl.dk_id);
    expect(flexIds).not.toContain(cpt.dk_id);
    expect(lineups[0]!.salary_used).toBeLessThanOrEqual(50000);
    // 1.5*6000 + 5*8000 = 49000. Star CPT would be 15000+40000=55000.
    expect(lineups[0]!.salary_used).toBe(49000);
  });

  it("CPT player is never also FLEX", async () => {
    const lineups = await solveShowdown(SHOWDOWN, { ...DEFAULT_SHOWDOWN, salaryCap: 50000, lineups: 1 });
    const idsIn = lineups[0]!.players.map((pl) => pl.dk_id);
    expect(new Set(idsIn).size).toBe(6);
  });
});

const SHOWDOWN_WIDE: OptPlayer[] = [
  p("star", "Star", "WR", "SEA", "NE", 11000, 30),
  p("cheap", "Cheap", "QB", "SEA", "NE", 6000, 20),
  ...Array.from({ length: 14 }, (_, i) => {
    const sea = i % 2 === 0;
    return p(
      `w${i}`,
      `Wide${i}`,
      sea ? "WR" : "RB",
      sea ? "SEA" : "NE",
      sea ? "NE" : "SEA",
      7000,
      14 - i * 0.3,
    );
  }),
];

describe("require stack and forced-in", () => {
  it("requireStack on puts stacked teammates in every lineup", async () => {
    const lineups = await solveClassic(CLASSIC, {
      ...DEFAULT_CLASSIC,
      lineups: 5,
      stackIds: ["gof", "stb"],
    });
    expect(lineups).toHaveLength(5);
    for (const lu of lineups) {
      const set = ids(lu);
      expect(set.has("gof")).toBe(true);
      expect(set.has("stb")).toBe(true);
    }
  });

  it("requireStack off keeps stacked players together or omits both", async () => {
    const lineups = await solveClassic(CLASSIC, {
      ...DEFAULT_CLASSIC,
      lineups: 5,
      requireStack: false,
      stackIds: ["gof", "stb"],
    });
    expect(lineups).toHaveLength(5);
    for (const lu of lineups) {
      const set = ids(lu);
      expect(set.has("gof")).toBe(set.has("stb"));
    }
  });

  it("three stacked QBs returns the validation message and no lineups", async () => {
    const pool = [...CLASSIC, p("bur", "Joe Burrow", "QB", "CIN", "CLE", 7200, 21)];
    await expect(
      solveClassic(pool, { ...DEFAULT_CLASSIC, stackIds: ["gof", "mah", "bur"] }),
    ).rejects.toThrow(/3 quarterbacks selected/);
    expect(
      classicForcedInError(pool, { ...DEFAULT_CLASSIC, stackIds: ["gof", "mah", "bur"] }),
    ).toMatch(/3 quarterbacks selected; a classic lineup has room for 1/);
  });

  it("stacked salary over the cap returns the salary message", async () => {
    await expect(
      solveClassic(CLASSIC, {
        ...DEFAULT_CLASSIC,
        stackIds: ["gib", "stb"],
        salaryCap: 15000,
        minSalary: 0,
      }),
    ).rejects.toThrow(/Forced-in players cost \$15,800/);
    expect(
      classicForcedInError(CLASSIC, {
        ...DEFAULT_CLASSIC,
        stackIds: ["gib", "stb"],
        salaryCap: 15000,
        minSalary: 0,
      }),
    ).toMatch(/the cap is \$15,000/);
  });

  it("locks ignore the 40% cap and appear in all ten lineups", async () => {
    const extra: OptPlayer[] = [];
    for (let i = 0; i < 4; i++) {
      extra.push(p(`qb${i}`, `QB${i}`, "QB", "CHI", "MIN", 5000, 8 - i * 0.1));
      extra.push(p(`rb${i}`, `RB${i}`, "RB", "MIN", "CHI", 4500, 7 - i * 0.1));
      extra.push(p(`wr${i}`, `WR${i}`, "WR", "BAL", "BUF", 4200, 6 - i * 0.1));
      extra.push(p(`te${i}`, `TE${i}`, "TE", "DAL", "PHI", 3800, 5 - i * 0.1));
      extra.push(p(`dst${i}`, `DST${i}`, "DST", "CHI", "MIN", 2500, 4 - i * 0.1));
    }
    const lineups = await solveClassic([...CLASSIC, ...extra], {
      ...DEFAULT_CLASSIC,
      lineups: 10,
      maxExposure: 40,
      minSalary: 0,
      maxPerTeam: 8,
      locks: ["gib", "stb"],
      stackN: 0,
      bringBack: 0,
      noQbVsDst: false,
    });
    expect(lineups).toHaveLength(10);
    const counts = new Map<string, number>();
    for (const lu of lineups) {
      const set = ids(lu);
      expect(set.has("gib")).toBe(true);
      expect(set.has("stb")).toBe(true);
      for (const id of set) counts.set(id, (counts.get(id) ?? 0) + 1);
    }
    for (const [id, n] of counts) {
      if (id === "gib" || id === "stb") continue;
      expect(n).toBeLessThanOrEqual(4);
    }
  });

  it("eight locks plus uniqueness stop after the first of five lineups", async () => {
    await expect(
      solveClassic(CLASSIC, {
        ...DEFAULT_CLASSIC,
        lineups: 5,
        minSalary: 0,
        stackN: 0,
        bringBack: 0,
        noQbVsDst: false,
        noRbVsDst: false,
        locks: ["gof", "coo", "pac", "wor", "sha", "moe", "and", "lac"],
      }),
    ).rejects.toThrow(/Generated 1 of 5 lineups/);
  });
});

describe("showdown lock and exposure", () => {
  it("lock means in the lineup, not CPT, and ignores the 40% cap", async () => {
    const lineups = await solveShowdown(SHOWDOWN_WIDE, {
      ...DEFAULT_SHOWDOWN,
      salaryCap: 50000,
      lineups: 5,
      maxExposure: 40,
      locks: ["star"],
    });
    expect(lineups).toHaveLength(5);
    const counts = new Map<string, number>();
    for (const lu of lineups) {
      const set = ids(lu);
      expect(set.has("star")).toBe(true);
      expect(lu.players.find((pl) => pl.dk_id === "star")?.slot).not.toBe("CPT");
      expect(lu.salary_used).toBeLessThanOrEqual(50000);
      for (const id of set) counts.set(id, (counts.get(id) ?? 0) + 1);
    }
    for (const [id, n] of counts) {
      if (id === "star") continue;
      expect(n).toBeLessThanOrEqual(2);
    }
  });

  it("rejects a showdown lineup that sits the same player_id as CPT and FLEX", async () => {
    const dual = [
      { ...p("star-cpt", "Star", "WR", "SEA", "NE", 10000, 30), player_id: "00-star" },
      { ...p("star-flx", "Star", "WR", "SEA", "NE", 10000, 30), player_id: "00-star" },
      p("cheap", "Cheap", "QB", "SEA", "NE", 6000, 20),
      p("a", "A", "RB", "SEA", "NE", 8000, 12),
      p("b", "B", "WR", "NE", "SEA", 8000, 11),
      p("c", "C", "TE", "SEA", "NE", 8000, 10),
      p("d", "D", "RB", "NE", "SEA", 8000, 9),
      p("e", "E", "WR", "SEA", "NE", 8000, 8),
    ];
    const lineups = await solveShowdown(dual, { ...DEFAULT_SHOWDOWN, salaryCap: 50000, lineups: 1 });
    const idsIn = lineups[0]!.players.map((pl) => pl.dk_id);
    expect(idsIn.includes("star-cpt") && idsIn.includes("star-flx")).toBe(false);
  });
});

describe("duplicate player_id", () => {
  it("classic solve refuses a pool with the same player twice", async () => {
    const dirty = [
      ...CLASSIC,
      { ...p("love2", "Jordan Love", "QB", "GB", "MIN", 6100, 18), player_id: "00-gof" },
    ];
    dirty[0] = { ...dirty[0]!, player_id: "00-gof" };
    await expect(solveClassic(dirty, { ...DEFAULT_CLASSIC, minSalary: 0 })).rejects.toThrow(
      /Jordan Love|Jared Goff|more than once/,
    );
  });
});

function lineupsToDfs(lineups: { lineup_id: string; salary_used: number; stack: string | null; proj_fpts: number; players: { slot: string; name: string; dk_id: string }[] }[]) {
  return lineups.map((lu) => ({
    lineup_id: lu.lineup_id,
    salary_used: lu.salary_used,
    stack: lu.stack,
    proj_fpts: lu.proj_fpts,
    sim_win_pct: null,
    sim_roi: null,
    players: lu.players.map((p) => ({ slot: p.slot, name: p.name, dk_id: p.dk_id })),
  }));
}

describe("strategic optimizer v2 controls & CI perf", () => {
  it("blocks RB vs opposing DST, caps maxPerGame, and caps maxLineupOwn in Classic & Showdown", async () => {
    // High-projection RB+opposing DST pair (gib on DET + nos on NO) should not coexist
    const withGames = CLASSIC.map((pl) => ({
      ...pl,
      game_id: `2026_08_${[pl.team, pl.opponent ?? ""].sort().join("_")}`,
      proj_own: pl.player_dk_id === "saq" || pl.player_dk_id === "jef" ? 0.35 : 0.1,
    }));
    const lineups = await solveClassic(withGames, {
      ...DEFAULT_CLASSIC,
      lineups: 2,
      minSalary: 0,
      noRbVsDst: true,
      maxPerGame: 3,
      maxLineupOwn: 130,
    });
    expect(lineups).toHaveLength(2);
    const byDk = new Map(withGames.map((pl) => [pl.player_dk_id, pl]));
    for (const lu of lineups) {
      const teams = lu.players.map((pl) => byDk.get(pl.dk_id)!);
      for (const rb of teams.filter((pl) => pl.position === "RB")) {
        expect(teams.some((pl) => pl.position === "DST" && pl.team === rb.opponent)).toBe(false);
      }
      const perGame = new Map<string, number>();
      for (const pl of teams) {
        if (pl.game_id) perGame.set(pl.game_id, (perGame.get(pl.game_id) ?? 0) + 1);
      }
      expect(Math.max(...perGame.values())).toBeLessThanOrEqual(3);
      expect(lu.ownership_sum ?? 0).toBeLessThanOrEqual(1.3001);
    }

    const sdLineups = await solveShowdown(SHOWDOWN, {
      ...DEFAULT_SHOWDOWN,
      lineups: 1,
      salaryCap: 50000,
      maxLineupOwn: 65,
    });
    expect(sdLineups[0]!.ownership_sum ?? 0).toBeLessThanOrEqual(0.6501);
  });

  it("applies leverageWeight and linear stack-anchored corrWeight via pairs", async () => {
    const chalk = { ...p("chalk", "Chalk WR", "WR", "DET", "NO", 5000, 15), proj_own: 0.45, p90: 18 };
    const sneak = { ...p("sneak", "Sneak WR", "WR", "DET", "NO", 5000, 15), proj_own: 0.03, p90: 25 };
    const levCtrl = { ...DEFAULT_CLASSIC, leverageWeight: 1 };
    expect(playerObjective(sneak, levCtrl, "classic")).toBeGreaterThan(
      playerObjective(chalk, levCtrl, "classic"),
    );

    const poolWithCorr = CLASSIC.map((pl) => ({ ...pl, player_id: `gsis-${pl.player_dk_id}` }));
    const pairs = [
      { player_id_a: "gsis-gof", player_id_b: "gsis-jam", corr_dk: 0.55 },
      { player_id_a: "gsis-gof", player_id_b: "gsis-ola", corr_dk: 0.35 },
    ];
    const lineups = await solveClassic(
      poolWithCorr,
      {
        ...DEFAULT_CLASSIC,
        lineups: 1,
        minSalary: 0,
        locks: ["gof"],
        corrWeight: 2,
      },
      () => 0,
      "classic",
      pairs,
    );
    expect(ids(lineups[0]!).has("jam")).toBe(true);
  });

  it("round-trips strategic v2 controls in URL and reverts to baseline when NEXT_PUBLIC_OPTIMIZER_V2=0", async () => {
    const v2State: SolveControls = {
      ...classicBaseline(),
      noRbVsDst: false,
      maxPerGame: 4,
      maxLineupOwn: 135,
      leverageWeight: 0.5,
      corrWeight: 0.75,
    };
    const sp = applySolveControls(v2State, new URLSearchParams(), false);
    expect(sp.get("noRbDst")).toBe("0");
    expect(sp.get("maxGame")).toBe("4");
    expect(sp.get("maxOwn")).toBe("135");
    expect(sp.get("lev")).toBe("0.5");
    expect(sp.get("corrW")).toBe("0.75");
    expect(parseSolveControls(sp, false)).toEqual(v2State);

    vi.stubEnv("NEXT_PUBLIC_OPTIMIZER_V2", "0");
    try {
      const parsedOff = parseSolveControls(sp, false);
      expect(parsedOff.noRbVsDst).toBe(false);
      expect(parsedOff.maxPerGame).toBeUndefined();
      expect(parsedOff.maxLineupOwn).toBeUndefined();
      expect(parsedOff.leverageWeight).toBeUndefined();
      expect(parsedOff.corrWeight).toBeUndefined();

      // With flag off, locked RB vs opposing DST is ignored (baseline behavior)
      expect(
        classicForcedInError(CLASSIC, {
          ...DEFAULT_CLASSIC,
          noQbVsDst: false,
          noRbVsDst: true,
          locks: ["pac", "lac"],
        }),
      ).toBeNull();
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("solves 20 constrained Classic lineups with scripts + v2 guardrails + corrWeight in under 2000ms", async () => {
    const teams: [string, string][] = [
      ["BUF", "BAL"],
      ["CIN", "TEN"],
      ["DET", "NO"],
      ["KC", "LAC"],
      ["PHI", "DAL"],
      ["SF", "SEA"],
    ];
    const perfPool: OptPlayer[] = [];
    const pairs = [];
    for (let g = 0; g < teams.length; g++) {
      const [away, home] = teams[g]!;
      const gid = `2026_09_${away}_${home}`;
      for (const [tm, opp] of [
        [away, home],
        [home, away],
      ] as const) {
        const qbId = `${tm}_qb`;
        perfPool.push({
          ...p(qbId, `${tm} QB`, "QB", tm, opp, 6200 + g * 200, 20.5 - g * 0.4),
          player_id: `p_${qbId}`,
          game_id: gid,
          proj_own: 0.12,
        });
        for (let r = 1; r <= 2; r++) {
          perfPool.push({
            ...p(`${tm}_rb${r}`, `${tm} RB${r}`, "RB", tm, opp, 5200 + r * 700, 14.5 - r * 1.5 - g * 0.2),
            player_id: `p_${tm}_rb${r}`,
            game_id: gid,
            proj_own: 0.14 - r * 0.03,
          });
        }
        for (let w = 1; w <= 3; w++) {
          const wrId = `${tm}_wr${w}`;
          perfPool.push({
            ...p(wrId, `${tm} WR${w}`, "WR", tm, opp, 4300 + (4 - w) * 900, 16.0 - w * 2.0 - g * 0.2),
            player_id: `p_${wrId}`,
            game_id: gid,
            proj_own: 0.15 - w * 0.03,
          });
          pairs.push({ player_id_a: `p_${qbId}`, player_id_b: `p_${wrId}`, corr_dk: 0.48 - w * 0.08 });
        }
        const teId = `${tm}_te`;
        perfPool.push({
          ...p(teId, `${tm} TE`, "TE", tm, opp, 3900 + g * 150, 10.5 - g * 0.2),
          player_id: `p_${teId}`,
          game_id: gid,
          proj_own: 0.08,
        });
        pairs.push({ player_id_a: `p_${qbId}`, player_id_b: `p_${teId}`, corr_dk: 0.32 });
        perfPool.push({
          ...p(`${tm}_dst`, `${tm} DST`, "DST", tm, opp, 2700 + g * 100, 7.8 - g * 0.1),
          player_id: `p_${tm}_dst`,
          game_id: gid,
          proj_own: 0.06,
        });
      }
    }

    const t0 = performance.now();
    const lineups = await solveClassic(
      perfPool,
      {
        ...DEFAULT_CLASSIC,
        lineups: 20,
        minSalary: 44000,
        maxExposure: 60,
        noRbVsDst: true,
        maxPerGame: 4,
        maxLineupOwn: 135,
        leverageWeight: 0.4,
        corrWeight: 0.5,
        gameScripts: [
          { gameId: "2026_09_BUF_BAL", script: "shootout", team: "BAL", hard: true },
          { gameId: "2026_09_CIN_TEN", script: "control", team: "CIN", hard: false },
        ],
      },
      () => 0,
      "classic",
      pairs,
    );
    const elapsedMs = performance.now() - t0;
    expect(lineups).toHaveLength(20);
    expect(elapsedMs).toBeLessThan(2000);
    const byDk = new Map(perfPool.map((pl) => [pl.player_dk_id, pl]));
    for (const lu of lineups) {
      expect(lu.ownership_sum ?? 0).toBeLessThanOrEqual(1.3501);
      const picked = lu.players.map((pl) => byDk.get(pl.dk_id)!);
      for (const rb of picked.filter((pl) => pl.position === "RB")) {
        expect(picked.some((pl) => pl.position === "DST" && pl.team === rb.opponent)).toBe(false);
      }
    }
  });
});
