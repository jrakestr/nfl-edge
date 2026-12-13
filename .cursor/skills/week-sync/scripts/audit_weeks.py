#!/usr/bin/env python3
"""Read-only 10-area audit across previous (W-1 + completed gaps) and upcoming (W) weeks.

Usage:
  uv run python .cursor/skills/week-sync/scripts/audit_weeks.py [--season 2026] [--week W]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import httpx

from nfl_edge import change_check, rebuild, storage, workflow
from nfl_edge.config import DATA_DIR, ROOT
from nfl_edge.db import read_sql
from nfl_edge.ingest import dk_salaries as dk_sal

DK_FOLDER = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs/01_Personal/DFS/DK-contest-entries"


def _scalar(sql: str, params: tuple = ()) -> int:
    df = read_sql(sql, params)
    if df.is_empty() or df[0, 0] is None:
        return 0
    return int(df[0, 0])


def _storage_count(bucket: str, prefix: str) -> str:
    try:
        base, headers = storage._base()
        with httpx.Client(timeout=15) as client:
            return str(len(storage.list_objects(client, base, headers, bucket, prefix)))
    except (storage.StorageError, httpx.HTTPError, ValueError) as exc:
        return f"err({type(exc).__name__})"


def _csv_data_rows(path: Path) -> int:
    with open(path, encoding="utf-8-sig") as f:
        return max(0, sum(1 for _ in f) - 1)


def audit(season: int, upcoming: int | None = None) -> int:
    w = upcoming or workflow.board_week(season)
    if w is None:
        print(f"error: no board week found for season {season}")
        return 1
    prev = max(1, w - 1)
    completed = rebuild.completed_weeks(season)

    print(f"Season {season} | Previous week P={prev} | Upcoming week W={w} | Completed={completed}\n")
    rows: list[tuple[str, str, str, str, str]] = []

    # 1. Upcoming W Sim + Change-Check + Upstream Gate
    newest_w = rebuild.newest_run(season, w)
    sched_w = rebuild.slate_games(season, w)
    cc = change_check.run(season, w)
    fp_w = _scalar(
        "select count(*)::int from raw.external_players where source='fantasypros' and season=%s and week=%s",
        (season, w),
    )
    bp_w = _scalar(
        "select count(*)::int from model.market_props where season=%s and week=%s",
        (season, w),
    )
    if newest_w is None:
        sim_state = f"MISSING (0/{sched_w} games; fp={fp_w}, bp={bp_w})"
        sim_status = "BLOCKED" if (fp_w == 0 or bp_w == 0) else "RUN"
        sim_cmd = (
            "blocked until FP + BettingPros wk W > 0"
            if sim_status == "BLOCKED"
            else f"nfl-edge sim --season {season} --week {w} --draws 20000 && nfl-edge storage push-draws --season {season} --week {w} && nfl-edge lines --season {season} --week {w}"
        )
    else:
        rid, ng, npg = newest_w
        draws_obj = _storage_count(storage.DRAWS_BUCKET, f"{season}/{w}/{rid}")
        verdicts_w = _scalar("select count(*)::int from model.verdicts where run_id=%s", (rid,))
        if cc["suggest_resim"]:
            reasons = "; ".join(
                f"{r.get('player', r.get('source'))}: {r.get('before')}->{r.get('after')}"
                for r in cc["reasons"][:3]
            )
            sim_state = f"STALE {rid[:8]} ({reasons}); storage_draws={draws_obj}"
            sim_status = "BLOCKED" if bp_w == 0 else "RUN"
            sim_cmd = (
                f"blocked on wk{w} BettingPros (0 rows); after BP: sim + push-draws + lines"
                if bp_w == 0
                else f"nfl-edge sim --season {season} --week {w} --draws 20000 && nfl-edge storage push-draws --season {season} --week {w} && nfl-edge lines --season {season} --week {w}"
            )
        elif ng != sched_w or npg != sched_w or verdicts_w < sched_w:
            sim_state = f"INCOMPLETE {rid[:8]} games={ng}/{sched_w} verdicts={verdicts_w}/{sched_w}"
            sim_status = "RUN"
            sim_cmd = f"nfl-edge lines --season {season} --week {w}"
        else:
            sim_state = f"OK {rid[:8]} ({ng}/{sched_w} games, verdicts={verdicts_w}, storage={draws_obj})"
            sim_status = "OK"
            sim_cmd = "-"
    rows.append((f"1. Wk {w} Sim & Lines", "model.sim_runs / verdicts", sim_status, sim_state, sim_cmd))

    # 2. Upcoming W Props
    pe_w = (
        _scalar("select count(*)::int from model.prop_edges where run_id=%s", (newest_w[0],))
        if newest_w
        else 0
    )
    if bp_w == 0:
        rows.append((
            f"2. Wk {w} Props",
            "market_props / prop_edges",
            "RUN",
            "0 market_props, 0 prop_edges",
            f"nfl-edge bettingpros --api --season {season} --week {w} && nfl-edge props --season {season} --week {w}",
        ))
    elif pe_w == 0:
        rows.append((
            f"2. Wk {w} Props",
            "market_props / prop_edges",
            "RUN",
            f"{bp_w} market_props, 0 prop_edges on newest run",
            f"nfl-edge props --season {season} --week {w}",
        ))
    else:
        rows.append((
            f"2. Wk {w} Props",
            "market_props / prop_edges",
            "OK",
            f"{bp_w} market_props, {pe_w} prop_edges",
            "-",
        ))

    # 3. Completed Weeks (< W) Prop Edges & Grading (catches Wk 8 + Wk P)
    unpriced_wks: list[str] = []
    prop_cmds: list[str] = []
    bp_p = _scalar(
        "select count(*)::int from model.market_props where season=%s and week=%s",
        (season, prev),
    )
    if bp_p == 0:
        unpriced_wks.append(f"wk{prev}:0_mp")
        prop_cmds.append(f"nfl-edge bettingpros --api --season {season} --week {prev}")
    gap_df = read_sql(
        """
        select mp.week::int as week,
               count(distinct mp.id)::int as mp_n,
               count(distinct pe.market_prop_id)::int as pe_n,
               count(distinct pe.market_prop_id) filter (where pe.graded_at is not null)::int as graded_n,
               (select count(*)::int from model.sim_runs r where r.season=mp.season and r.week=mp.week) as runs_n
        from model.market_props mp
        left join model.prop_edges pe on pe.market_prop_id = mp.id
        where mp.season = %s and mp.week < %s
        group by mp.season, mp.week
        order by mp.week
        """,
        (season, w),
    )
    for r in gap_df.to_dicts():
        wk, mp_n, pe_n, gr_n, runs_n = r["week"], r["mp_n"], r["pe_n"], r["graded_n"], r["runs_n"]
        if runs_n == 0 and pe_n == 0:
            unpriced_wks.append(f"wk{wk}:{mp_n}mp/no_sim")
        elif pe_n == 0 or gr_n == 0:
            unpriced_wks.append(f"wk{wk}:{mp_n}mp/{pe_n}pe/{gr_n}graded")
            prop_cmds.append(
                f"nfl-edge props --season {season} --week {wk} && nfl-edge grade --season {season} --week {wk}"
            )
    if prop_cmds:
        rows.append((
            f"3. Prior Props (<=Wk {prev})",
            "model.prop_edges",
            "RUN",
            ", ".join(unpriced_wks),
            " ; ".join(prop_cmds),
        ))
    else:
        rows.append((
            f"3. Prior Props (<=Wk {prev})",
            "model.prop_edges",
            "OK",
            ", ".join(unpriced_wks) if unpriced_wks else f"all priced & graded through wk{prev}",
            "-",
        ))

    # 4. Research Lab (P and W, plus any gap >=6)
    rf_missing = [
        wk for wk in sorted({prev, w})
        if _scalar("select count(*)::int from model.research_fields where season=%s and week=%s", (season, wk)) == 0
    ]
    if rf_missing:
        cmds = " && ".join(f"nfl-edge research build --season {season} --week {wk}" for wk in rf_missing)
        rows.append(("4. Research Lab", "model.research_fields", "RUN", f"missing weeks {rf_missing}", cmds))
    else:
        n_p = _scalar("select count(*)::int from model.research_fields where season=%s and week=%s", (season, prev))
        n_w = _scalar("select count(*)::int from model.research_fields where season=%s and week=%s", (season, w))
        rows.append(("4. Research Lab", "model.research_fields", "OK", f"wk{prev}={n_p}, wk{w}={n_w}", "-"))

    # 5. ESPN Live (P and W)
    live_p = _scalar("select count(*)::int from raw.live_games where season=%s and week=%s", (season, prev))
    sched_p = rebuild.slate_games(season, prev)
    live_w = _scalar("select count(*)::int from raw.live_games where season=%s and week=%s", (season, w))
    started_w = _scalar(
        "select count(*)::int from raw.schedules where season=%s and week=%s and game_type='REG' and gameday::date <= current_date",
        (season, w),
    )
    if live_p < sched_p:
        rows.append((
            "5. ESPN Live",
            "raw.live_games",
            "RUN",
            f"wk{prev}:{live_p}/{sched_p}, wk{w}:{live_w}/{sched_w}",
            f"nfl-edge ingest live --season {season} --week {prev}",
        ))
    elif live_w < sched_w and started_w > 0:
        rows.append((
            "5. ESPN Live",
            "raw.live_games",
            "RUN",
            f"wk{prev}:{live_p}/{sched_p}, wk{w}:{live_w}/{sched_w} (started={started_w})",
            f"nfl-edge ingest live --season {season} --week {w}",
        ))
    elif live_w == 0:
        rows.append((
            "5. ESPN Live",
            "raw.live_games",
            "WAIT",
            f"wk{prev}:{live_p}/{sched_p} OK; wk{w}:0/{sched_w} (ESPN scoreboard still on wk{prev} pre-Wed)",
            f"auto-populates once ESPN scoreboard flips to wk{w}",
        ))
    else:
        rows.append(("5. ESPN Live", "raw.live_games", "OK", f"wk{prev}:{live_p}/{sched_p}, wk{w}:{live_w}/{sched_w}", "-"))

    # 6. Upcoming W DFS Lineups
    slates_w = [s for s, _, _ in dk_sal.week_dk_csvs(season, w)]
    if newest_w and slates_w:
        rid = newest_w[0]
        built = read_sql(
            "select slate_id, count(*)::int as n from model.dfs_lineups where run_id=%s group by 1",
            (rid,),
        )
        built_map = {r["slate_id"]: int(r["n"]) for r in built.to_dicts()}
        done_s = [s for s in slates_w if built_map.get(f"{season}_{w:02d}_{s}", 0) >= 150]
        todo_s = [s for s in slates_w if s not in done_s]
        if todo_s:
            st = "BLOCKED" if cc["suggest_resim"] else "RUN"
            cmd = (
                "re-sim wk W first so DFS builds on fresh injuries"
                if cc["suggest_resim"]
                else f"nfl-edge phase dfs --season {season} --week {w}"
            )
            rows.append((
                f"6. Wk {w} DFS",
                "dfs_lineups / exposure",
                st,
                f"{len(done_s)}/{len(slates_w)} slates on {rid[:8]}",
                cmd,
            ))
        else:
            rows.append((
                f"6. Wk {w} DFS",
                "dfs_lineups / exposure",
                "OK",
                f"{len(done_s)}/{len(slates_w)} slates x150 on {rid[:8]}",
                "-",
            ))
    else:
        rows.append((
            f"6. Wk {w} DFS",
            "dfs_lineups / exposure",
            "BLOCKED",
            f"sim={'yes' if newest_w else 'no'}, csvs={len(slates_w)}",
            f"fetch salaries + sim wk {w} first",
        ))

    # 7. Salary CSVs, DB & Storage (W + read-only P check)
    csvs_w = dk_sal.week_dk_csvs(season, w)
    db_sal = read_sql(
        "select slate_id, count(*)::int as n from raw.dk_salaries where slate_id like %s group by 1",
        (f"{season}_{w:02d}_%",),
    )
    db_map = {r["slate_id"]: int(r["n"]) for r in db_sal.to_dicts()}
    stor_sal = _storage_count(storage.SALARY_BUCKET, f"{season}/wk{w:02d}")
    mismatches = []
    for s, path, _ in csvs_w:
        sid = f"{season}_{w:02d}_{s}"
        expected_n = _csv_data_rows(path)
        actual_n = db_map.get(sid, 0)
        if actual_n != expected_n:
            mismatches.append(f"{s}:db={actual_n}!=csv={expected_n}")
    if not csvs_w or mismatches or stor_sal != str(len(csvs_w)):
        rows.append((
            f"7. Wk {w} Salaries",
            "raw.dk_salaries / Storage",
            "RUN",
            f"csv={len(csvs_w)} storage={stor_sal} mismatches={mismatches or 'none'}",
            f"nfl-edge dk-fetch --season {season} --week {w} && nfl-edge phase salaries --season {season} --week {w}",
        ))
    else:
        p_sal = _scalar(
            "select count(distinct slate_id)::int from raw.dk_salaries where slate_id like %s",
            (f"{season}_{prev:02d}_%",),
        )
        rows.append((
            f"7. Wk {w} Salaries",
            "raw.dk_salaries / Storage",
            "OK",
            f"wk{w}: {len(csvs_w)} slates match CSV/DB/Storage (wk{prev}: {p_sal} slates)",
            "-",
        ))

    # 8. Previous Week P Sim Chain & Actuals
    stats_p = _scalar("select count(*)::int from raw.player_stats_weekly where season=%s and week=%s", (season, prev))
    fpts_p = _scalar("select count(*)::int from model.player_fpts_actual where season=%s and week=%s", (season, prev))
    sa_p = _scalar("select count(*)::int from model.slate_actuals where season=%s and week=%s", (season, prev))
    runs_p = _scalar("select count(*)::int from model.sim_runs where season=%s and week=%s", (season, prev))
    ppa_p = _scalar("select count(*)::int from model.player_proj_actual where season=%s and week=%s", (season, prev))
    elo_p = _scalar("select count(*)::int from model.elo_updates where season=%s and week=%s", (season, prev))
    miss_p = rebuild.games_missing_result(season, prev)
    if stats_p == 0 or fpts_p == 0 or sa_p == 0:
        rows.append((
            f"8. Wk {prev} Chain & Actuals",
            "stats / actuals / grade",
            "RUN",
            f"stats={stats_p} fpts_actual={fpts_p} slate_actuals={sa_p}",
            f"nfl-edge ingest --season {season} --week {prev} && nfl-edge actuals --season {season} --week {prev} && nfl-edge score-actuals --season {season}",
        ))
    elif runs_p == 0:
        rows.append((
            f"8. Wk {prev} Sim Chain",
            "sim_runs / results / elo",
            "NO_SIM",
            f"0 pre-kickoff sims for wk{prev} (stats={stats_p}, actuals={sa_p}); ppa={ppa_p}, elo={elo_p}",
            "fail-closed: never sim a completed week post-game",
        ))
    elif miss_p:
        rows.append((
            f"8. Wk {prev} Sim Chain",
            "sim_runs / results / elo",
            "WAIT",
            f"awaiting finals: {','.join(miss_p)}",
            f"nfl-edge ingest --season {season} --lines-only",
        ))
    elif ppa_p == 0 or elo_p == 0 or prev in rebuild.ungraded_completed_weeks(season):
        rows.append((
            f"8. Wk {prev} Sim Chain",
            "sim_runs / results / elo",
            "RUN",
            f"runs={runs_p} ppa={ppa_p} elo={elo_p}",
            f"nfl-edge grade --season {season} --week {prev} && nfl-edge player-bias --season {season}",
        ))
    else:
        rows.append((
            f"8. Wk {prev} Sim Chain",
            "sim_runs / results / elo",
            "OK",
            f"graded (runs={runs_p}, ppa={ppa_p}, elo={elo_p})",
            "-",
        ))

    # 9. DK Contest History & Standings (<= P)
    latest_hist = read_sql("select max(contest_time)::text as t from raw.dk_entry_history")
    hist_t = latest_hist[0, "t"][:10] if not latest_hist.is_empty() and latest_hist[0, "t"] else "none"
    loaded_mains = {
        r["slate_id"]
        for r in read_sql("select distinct slate_id from raw.dk_contests where slate_id is not null").to_dicts()
    }
    missing_mains = [wk for wk in completed if f"{season}_{wk:02d}_main" not in loaded_mains]
    folder_nonempty = (
        [p for p in DK_FOLDER.iterdir() if p.is_file() and p.stat().st_size > 0 and p.suffix.lower() in {".csv", ".zip"}]
        if DK_FOLDER.exists()
        else []
    )
    if missing_mains:
        rows.append((
            "9. DK History & Contests",
            "dk_entry_history / contests",
            "MANUAL",
            f"history max={hist_t}; missing main contests wks {missing_mains} (folder files={len(folder_nonempty)})",
            f'drop exports into "{DK_FOLDER}" then: nfl-edge ingest dk-folder "{DK_FOLDER}"',
        ))
    else:
        rows.append((
            "9. DK History & Contests",
            "dk_entry_history / contests",
            "OK",
            f"history max={hist_t}; main contests 1..{prev} loaded",
            "-",
        ))

    # 10. NFLGameSim Benchmark (P and W)
    ngs_missing = []
    ngs_runnable = []
    for wk in (prev, w):
        eg = _scalar(
            "select count(*)::int from raw.external_games where source='nflgamesim' and season=%s and week=%s",
            (season, wk),
        )
        ep = _scalar(
            "select count(*)::int from raw.external_players where source='nflgamesim' and season=%s and week=%s",
            (season, wk),
        )
        paste = ROOT / "docs" / f"nflgamesim-week{wk}.md"
        pcsv = DATA_DIR / "benchmarks" / f"nflgamesim_players_{season}_week{wk:02d}.csv"
        if eg == 0:
            if paste.exists():
                ngs_runnable.append(f"nfl-edge benchmark nflgamesim --season {season} --week {wk} --file {paste}")
            else:
                ngs_missing.append(f"wk{wk}:games")
        if ep == 0:
            if pcsv.exists():
                ngs_runnable.append(f"nfl-edge benchmark nflgamesim-players --season {season} --week {wk} --file {pcsv}")
            else:
                ngs_missing.append(f"wk{wk}:players")
    if ngs_runnable:
        rows.append((
            "10. NFLGameSim",
            "external_games / players",
            "RUN",
            f"files ready on disk; missing={ngs_missing or 'none'}",
            " && ".join(ngs_runnable),
        ))
    elif ngs_missing:
        rows.append((
            "10. NFLGameSim",
            "external_games / players",
            "MANUAL",
            f"missing {', '.join(ngs_missing)}",
            f"paste into docs/nflgamesim-week{prev}.md / week{w}.md then run benchmark nflgamesim",
        ))
    else:
        rows.append(("10. NFLGameSim", "external_games / players", "OK", f"wk{prev} & wk{w} loaded", "-"))

    # Print formatted table
    headers = ("Area", "Table / Artifact", "Status", "State", "Action")
    widths = [max(len(str(r[i])) for r in [headers, *rows]) for i in range(5)]
    widths[3] = min(widths[3], 56)
    fmt = f"{{:<{widths[0]}}}  {{:<{widths[1]}}}  {{:<{widths[2]}}}  {{:<{widths[3]}}}  {{}}"
    print(fmt.format(*headers))
    print("-" * (sum(widths[:4]) + 28))
    for r in rows:
        st = r[3] if len(r[3]) <= 56 else r[3][:53] + "..."
        print(fmt.format(r[0], r[1], r[2], st, r[4]))
    return 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, default=2026)
    ap.add_argument("--week", type=int, default=None, help="Override upcoming week W")
    args = ap.parse_args()
    raise SystemExit(audit(args.season, args.week))


if __name__ == "__main__":
    main()
