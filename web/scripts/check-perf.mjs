#!/usr/bin/env node
/**
 * Measure cold + warm SSR latency for the core web routes against production or local `next start`.
 *
 * Usage:
 *   node scripts/check-perf.mjs
 *   node scripts/check-perf.mjs --url http://localhost:3000 --week 14
 *   node scripts/check-perf.mjs --url https://nfl-edge-tau.vercel.app --week 14 --enforce
 */

const args = process.argv.slice(2);
function flag(name, fallback) {
  const i = args.indexOf(`--${name}`);
  return i >= 0 && args[i + 1] ? args[i + 1] : fallback;
}

const baseUrl = flag("url", "https://nfl-edge-tau.vercel.app").replace(/\/+$/, "");
const week = Number(flag("week", "14"));
const enforce = args.includes("--enforce");
const boardBudgetMs = Number(flag("budget-board", "1500"));
const playersBudgetMs = Number(flag("budget-players", "2000"));
const warmBudgetMs = Number(flag("budget-warm", "1000"));

function hasStreamError(html) {
  return (
    html.includes("__next_error__") ||
    html.includes("NEXT_HTTP_ERROR") ||
    html.includes("Application error") ||
    /:E\{\\"digest\\"/.test(html)
  );
}

const ROUTES = [
  {
    name: "Edge board",
    path: `/week/${week}`,
    coldBudgetMs: boardBudgetMs,
    warmBudgetMs,
    check: (html) => !hasStreamError(html) && html.includes("data-view"),
  },
  {
    name: "Players",
    path: `/week/${week}/players/dk/main`,
    coldBudgetMs: playersBudgetMs,
    warmBudgetMs,
    check: (html) => !hasStreamError(html) && (html.includes("/players/") || html.includes("Players")),
  },
];

async function sample(url, check) {
  const start = performance.now();
  const res = await fetch(url, { redirect: "follow" });
  const ttfbMs = Math.round(performance.now() - start);
  const body = await res.text();
  const totalMs = Math.round(performance.now() - start);
  return {
    status: res.status,
    ttfbMs,
    totalMs,
    bytes: body.length,
    ok: res.status === 200 && check(body),
  };
}

const rows = [];
let failed = false;

for (const route of ROUTES) {
  const url = `${baseUrl}${route.path}`;
  const cold = await sample(url, route.check);
  const warm = await sample(url, route.check);
  const coldPass = cold.ok && cold.totalMs <= route.coldBudgetMs;
  const warmPass = warm.ok && warm.totalMs <= route.warmBudgetMs;
  if (!cold.ok || !warm.ok || (enforce && (!coldPass || !warmPass))) {
    failed = true;
  }
  rows.push({
    route: route.name,
    path: route.path,
    cold_status: cold.status,
    cold_ttfb_ms: cold.ttfbMs,
    cold_total_ms: cold.totalMs,
    cold_budget_ms: route.coldBudgetMs,
    warm_total_ms: warm.totalMs,
    warm_budget_ms: route.warmBudgetMs,
    pass: coldPass && warmPass,
  });
}

console.table(rows);
if (failed) {
  process.exitCode = 1;
}
