"""Load the week once. Current forecasts and lookback outcomes never share a query."""
from __future__ import annotations

from collections import defaultdict

from psycopg.rows import dict_row

from ..db import conn
from ..research.audit_questions import evaluate_player_verdict
from ..research.chalk import ChalkRow, chalk_reason, history_before
from .evidence import _adjusted, build_pack


def load_history(season: int, week: int, run_id: str) -> dict:
    params = {"s": season, "w": week, "rid": run_id, "slate": f"{season}_{week:02d}_main"}
    with conn() as c, c.cursor(row_factory=dict_row) as cur:
        def rows(query):
            cur.execute(query, params)
            return cur.fetchall()

        ratings = rows("""
            select distinct on (team) season, week, team, rating from model.team_elo
            where (season,week)<(%(s)s,%(w)s) order by team, season desc, week desc
        """)
        errors = rows("""
            select season, week, game_id, home_team, away_team,
                   actual_margin-expected_margin as margin_error
            from model.elo_updates where season=%(s)s and week<%(w)s
            order by week desc, game_id
        """)
        results = rows("""
            select distinct on (r.ref_id,r.market_type) s.season,s.week,r.ref_id as game_id,
                   r.market_type,r.side,r.outcome,r.clv_points::float8 as clv,
                   r.pnl::float8 as pnl,r.market_line_id
            from model.results r join model.sim_runs s using(run_id)
            where s.season=%(s)s and s.week<%(w)s and r.is_last_snapshot
              and r.predated_kickoff and r.verdict_pick and r.pnl is not null
            order by r.ref_id,r.market_type,s.created_at desc,r.market_line_id desc
        """)
        residuals = rows("""
            select distinct on (a.player_id,a.week) a.player_id,a.season,a.week,
                   a.residual_dk::float8 as residual,a.game_id
            from model.player_proj_actual a join model.sim_runs r using(run_id)
            join raw.schedules g on g.game_id=a.game_id
            where a.season=%(s)s and a.week<%(w)s and a.residual_dk is not null
              and r.created_at < ((g.gameday+nullif(trim(g.gametime),'')::time)
                                  at time zone 'America/New_York')
            order by a.player_id,a.week desc,r.created_at desc
        """)
        judgments = rows("""
            select j.player_id,j.week,j.state_hash,j.question_id,j.kind,j.value::float8,
                   j.confidence::float8,j.created_at::text as stamp
            from model.jev_judgments j
            join model.research_fields f using(season,week,player_id)
            join raw.schedules g on g.game_id=f.game_id
            where j.season=%(s)s and j.week<=%(w)s and j.slate='main'
              and greatest(j.news_asof,j.created_at) <
                ((g.gameday+nullif(trim(g.gametime),'')::time) at time zone 'America/New_York')
            order by j.created_at desc,j.id desc
        """)
        past_chalk = rows("""
            with contests as (
                select distinct on (slate_id) contest_key,slate_id,
                    split_part(slate_id,'_',2)::int as week
                from raw.dk_contests where slate_id like %(s)s::text || '\\_%%\\_main'
                  and split_part(slate_id,'_',2)::int < %(w)s
                order by slate_id,entries desc,contest_key
            )
            select c.week,min(s.player_id) as player_id,p.player_name as name,p.position,
                   min(s.salary) as salary,p.own::float8,p.fpts::float8
            from contests c join raw.dk_contest_player_totals p using(contest_key)
            join raw.dk_salaries s on s.site='dk' and s.slate_id=c.slate_id
              and lower(trim(s.name))=lower(trim(p.player_name))
            where s.player_id is not null and s.salary>0 and p.own>=0.15 and p.fpts is not null
            group by c.week,p.player_name,p.position,p.own,p.fpts
            having count(distinct s.player_id)=1
        """)
        players = rows("""
            select distinct on (p.player_id) p.player_id,p.game_id,p.team,p.position,
                   p.fpts_dk_mean::float8 as sim,fp.fpts_dk::float8 as fp,
                   e.leverage::float8, e.own_field_sim::float8 as ownership,
                   fp.ingested_at::text as fp_asof
            from model.proj_players p join raw.schedules g on g.game_id=p.game_id
            left join raw.external_players fp on fp.player_id=p.player_id
              and fp.source='fantasypros' and fp.season=%(s)s and fp.week=%(w)s
              and fp.ingested_at < ((g.gameday+nullif(trim(g.gametime),'')::time)
                                    at time zone 'America/New_York')
            left join model.dfs_exposure e on e.run_id=p.run_id and e.site='dk'
              and e.slate_id=%(slate)s and e.player_id=p.player_id
            where p.run_id=%(rid)s order by p.player_id,fp.ingested_at desc
        """)
        cached = rows("""
            select distinct on (after->>'cache_key') after->>'cache_key' as key,
                   debate_id::text,reason,after->>'status' as status,
                   (after->>'confidence')::float8 as confidence
            from ops.event_log where season=%(s)s and week=%(w)s and type='debate_resolved'
              and after->>'cache_key' is not null order by after->>'cache_key',id desc
        """)

    # Never combine answers from different audited states of the same player.
    states = {}
    for row in judgments:
        key = (row["week"], row["player_id"])
        state, answers = states.setdefault(key, (row["state_hash"], {}))
        if state == row["state_hash"]:
            answers.setdefault(row["question_id"], row)
    checks = {key: evaluate_player_verdict(answers) for key, (_, answers) in states.items()}
    grades = []
    for row in residuals:
        judgment = checks.get((row["week"], row["player_id"]))
        if judgment:
            grades.append({**row, "verdict": judgment.verdict})
    chalk = history_before([ChalkRow(**r) for r in past_chalk], week)
    tags = []
    for p in players:
        pid = p["player_id"]
        p["adjusted"] = _adjusted(p)
        evaluation = checks.get((week, pid))
        if evaluation:
            p["verdict"] = evaluation.verdict
            p["reasons"] = evaluation.reasons
            p["state_hash"] = states[week, pid][0]
        tag = chalk_reason(p["ownership"], chalk.get(pid))
        if tag:
            tags.append({"season": season, "week": max(chalk[pid].chalk_weeks),
                         "player_id": pid, "reason": tag})
    history = build_pack(season=season, week=week, elo=ratings, elo_updates=errors,
                         results=results, residuals=residuals, jev=grades, chalk=tags)
    history["players"] = {p["player_id"]: p for p in players}
    history["cache"] = {r["key"]: r for r in cached}
    return history


def topic_pack(history: dict, item: dict, run_id: str) -> dict:
    """Only send rows relevant to this specific game or nine-player lineup to Jev."""
    if "game_id" in item:
        players = [p for p in history["players"].values() if p["game_id"] == item["game_id"]]
        players = sorted(players, key=lambda p: p["sim"] or 0, reverse=True)[:10]
        teams = {item["home_team"], item["away_team"]}
    else:
        players = [history["players"][pid] for pid in item["player_ids"]
                   if pid in history["players"]]
        teams = {p["team"] for p in players}
    ids = {p["player_id"] for p in players}
    pack = {"run_id": run_id, "projections": players}
    pack["elo"] = [r for r in history["elo"] if r["team"] in teams]
    ratings = {r["team"]: r["rating"] for r in pack["elo"]}
    if item.get("home_team") in ratings and item.get("away_team") in ratings:
        pack["elo_gap"] = ratings[item["home_team"]] - ratings[item["away_team"]]
    pack["elo_updates"] = [r for r in history["elo_updates"]
                           if teams.intersection((r["home_team"], r["away_team"]))][:6]
    for group in ("residuals", "jev", "chalk"):
        by_player = defaultdict(list)
        for row in history[group]:
            if row["player_id"] in ids:
                by_player[row["player_id"]].append(row)
        pack[group] = [r for rows in by_player.values() for r in rows[:3]]
    similar = [r for r in history["results"] if r["market_type"] == item.get("market_type")
               and r["side"] == item.get("side")]
    clv = [r["clv"] for r in similar if r["clv"] is not None]
    pack["results"] = {
        "picks": len(similar), "wins": sum(r["outcome"] == 1 for r in similar),
        "losses": sum(r["outcome"] == 0 for r in similar),
        "mean_clv": sum(clv) / len(clv) if clv else None,
        "latest": sorted(similar, key=lambda r: r["week"], reverse=True)[:3],
    }
    pack["current"] = {key: item[key] for key in (
        "game_id", "market_type", "side", "market_line_id", "pick_label", "edge", "price",
        "mean_spread", "mean_total", "spread_line", "total_line", "captured_at", "gap",
        "lineup_id", "names", "proj_fpts", "salary_used", "sim_roi", "sim_win_pct",
    ) if key in item}
    return pack
