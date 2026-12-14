/**
 * Postgres client for server components. Read-only by convention (and by role, once
 * migration 0006's `web_reader` is the user in DATABASE_URL).
 *
 * DATABASE_URL must be Supabase's Supavisor pooler URI (IPv4; the direct host is IPv6-only
 * and unreachable from Vercel).
 * - Transaction pooler (port 6543): multiplexes many serverless instances onto Postgres
 *   backends and disables prepared statements (`prepare: false`).
 * - Session pooler (port 5432): capped at 15 total clients across all instances, so the
 *   default per-process pool stays small (`max: 2`, `idle_timeout: 5`) to avoid
 *   `EMAXCONNSESSION`. `PG_POOL_MAX` overrides the pool size.
 * The value of DATABASE_URL is never logged.
 */
import postgres, { type Sql } from "postgres";

declare global {
  var __nflEdgeSql: Sql | undefined;
}

function isTransactionPooler(url: string): boolean {
  try {
    return new URL(url).port === "6543";
  } catch {
    return false;
  }
}

function poolMax(txMode: boolean): number {
  const n = Number(process.env.PG_POOL_MAX);
  if (Number.isInteger(n) && n > 0) return n;
  return txMode ? 6 : 2;
}

export function sql(): Sql {
  if (globalThis.__nflEdgeSql) return globalThis.__nflEdgeSql;
  const url = process.env.DATABASE_URL;
  if (!url) throw new Error("DATABASE_URL is not set (web/.env.local locally, project env on Vercel)");
  const txMode = isTransactionPooler(url);
  const client = postgres(url, {
    max: poolMax(txMode),
    idle_timeout: txMode ? 10 : 5,
    connect_timeout: 10,
    prepare: !txMode,
    ssl: "require",
    // numeric/decimal come back as strings by default; the queries cast to float8 instead.
  });
  globalThis.__nflEdgeSql = client; // one pool per process; survives dev HMR
  return client;
}
