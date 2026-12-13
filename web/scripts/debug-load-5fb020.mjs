import { chromium } from "playwright";
import postgres from "postgres";

const auto = process.argv.includes("--auto");
const origin = process.argv.includes("--local") ? "http://localhost:3000" : "https://nfl-edge-tau.vercel.app";
const runId = `${origin.includes("localhost") ? "local" : "production"}-${Date.now()}`;
const pending = [];
// #region agent log
function record(hypothesisId, message, data) {
  pending.push(fetch('http://127.0.0.1:7555/ingest/8c0c746b-48d7-47a0-8506-df0942b2f9e9',{method:'POST',headers:{'Content-Type':'application/json','X-Debug-Session-Id':'5fb020'},body:JSON.stringify({sessionId:'5fb020',runId,hypothesisId,location:'debug-load-5fb020.mjs:8',message,data,timestamp:Date.now()})}).catch(()=>{}));
}
// #endregion

const browser = await chromium.launch({ headless: auto });
const page = await browser.newPage();
let start = performance.now();
let attempt = 0;
let background = 0;
let active = 0;
const preloads = new Set();
const elapsed = () => Math.round(performance.now() - start);
// #region agent log
const db = process.env.DATABASE_URL && postgres(process.env.DATABASE_URL, {
  max: 1, ssl: "require", idle_timeout: 10, connect_timeout: 8, prepare: false,
});
let sampling = false;
let samples = 0;
const outstanding = new Set();
const sample = async () => {
  if (!db || sampling || samples >= 12 || (!outstanding.size && !preloads.size)) return;
  sampling = true;
  samples++;
  const at = elapsed();
  const current = attempt;
  const inflight = [...outstanding].map((req) => route(req.url()));
  const prefetches = [...new Set([...preloads].map((req) => route(req.url())))];
  try {
    const activity = await db`
      select case when query ilike '%raw.depth_charts%' and query ilike '%with cutoff%' then 'injury flags'
                  when query ilike '%raw.depth_charts%' then 'other depth'
                  when query ilike '%model.player_usage_weekly%' then 'usage'
                  when query ilike '%model.player_proj_actual%' then 'accuracy'
                  when query ilike '%model.proj_players%' then 'projections'
                  else 'other' end as kind,
             count(*)::int as concurrent,
             round(max(extract(epoch from clock_timestamp()-query_start))*1000)::int as longest_ms
      from pg_stat_activity where datname=current_database() and state='active'
        and pid<>pg_backend_pid() and backend_type='client backend'
        and (query ilike '%raw.%' or query ilike '%model.%')
      group by 1`;
    record("B,D", "Concurrent reads during page load", { current, at, inflight, prefetches, activity });
  } catch {
    record("B", "Database timings unavailable", { current, at });
  } finally {
    sampling = false;
  }
};
const sampler = setInterval(sample, 4000);
page.on("requestfinished", (req) => outstanding.delete(req));
page.on("requestfailed", (req) => outstanding.delete(req));
// #endregion
function route(url) {
  const { pathname } = new URL(url);
  if (pathname === "/") return "home";
  if (/^\/week\/\d+$/.test(pathname)) return "board";
  return pathname.match(/^\/(?:week\/\d+\/)?(games|players|props|optimize|dfs|research|review|grading|league|history|lineups|workflow|claims)(?:\/|$)/)?.[1] ?? "other";
}

page.on("request", (req) => {
  if (new URL(req.url()).origin !== origin) return;
  const headers = req.headers();
  if (headers["next-router-prefetch"] || headers["next-router-segment-prefetch"] || headers.purpose === "prefetch") {
    preloads.add(req);
    background++;
    active++;
  } else if (req.isNavigationRequest() || headers.rsc) {
    outstanding.add(req);
    // #region agent log
    record("A,B,D,E", "Page request started", { attempt, page: route(req.url()), ms: elapsed(), active });
    // #endregion
  }
});
page.on("requestfailed", (req) => { if (preloads.delete(req)) active--; });
page.on("requestfinished", (req) => {
  if (preloads.delete(req)) { active--; return; }
  if (new URL(req.url()).origin !== origin || !(req.isNavigationRequest() || req.headers().rsc)) return;
  const t = req.timing();
  // #region agent log
  record("A,B,E", "Page response finished", { attempt, page: route(req.url()), ms: elapsed(), document: req.isNavigationRequest(), firstByte: Math.round(t.responseStart), end: Math.round(t.responseEnd) });
  // #endregion
});
await page.exposeFunction("loadSample", (url, event, metrics) => {
  if (new URL(url).origin !== origin) return;
  if (event === "navigation") {
    start = performance.now();
    attempt++;
  }
  // #region agent log
  record("A,B,C,D,E", event, { attempt, page: route(url), ms: elapsed(), background, active, ...metrics });
  // #endregion
});
await page.addInitScript(() => {
  let busy = 0;
  new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) busy += entry.duration;
  }).observe({ type: "longtask", buffered: true });
  let last;
  document.addEventListener("click", (e) => {
    const href = e.target.closest("a[href]")?.href;
    if (href && new URL(href).pathname !== location.pathname) window.loadSample(href, "navigation", {});
  }, true);
  new MutationObserver(() => {
    if (last === location.pathname) return;
    const main = document.querySelector("main");
    if (!main || main.querySelector('[aria-busy="true"]') || main.innerText.trim().length < 50) return;
    last = location.pathname;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      const nav = performance.getEntriesByType("navigation")[0];
      const scripts = performance.getEntriesByType("resource").filter((r) => r.initiatorType === "script");
      window.loadSample(location.href, "Visible page content", {
        clock: Math.round(performance.now()), firstPaint: performance.getEntriesByName("first-contentful-paint")[0]?.startTime,
        serverStart: Math.round(nav.responseStart), documentEnd: Math.round(nav.responseEnd),
        documentBytes: nav.encodedBodySize, scriptBytes: scripts.reduce((n, s) => n + s.encodedBodySize, 0),
        longTasksMs: Math.round(busy), board: !!main.querySelector("[data-view]"),
      });
    }));
  }).observe(document, { childList: true, subtree: true });
});

try {
  start = performance.now();
  await page.goto(origin, { waitUntil: "commit" });
  if (auto) {
    await page.locator("main [data-view]").first().waitFor();
    await page.waitForLoadState("networkidle");
    const board = page.url();
    for (const url of [board, origin, board.replace(/\/week\/\d+.*/, "/players")]) {
      attempt++;
      start = performance.now();
      await page.goto(url, { waitUntil: "commit" });
      await page.waitForFunction(() => document.querySelector("main")?.innerText.trim().length >= 50);
      await page.waitForLoadState("networkidle");
    }
  } else {
    await page.waitForEvent("close", { timeout: 0 });
  }
} finally {
  clearInterval(sampler);
  if (db) await db.end({ timeout: 2 });
  // #region agent log
  record("D", "Background request totals", { background, active });
  // #endregion
  await Promise.all(pending);
  await browser.close();
}
