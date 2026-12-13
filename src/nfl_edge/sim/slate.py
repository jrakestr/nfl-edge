"""Run the simulator for every game of a week: priors -> game -> players -> scoring -> parquet + summaries.

Persisted:
  data/draws/{season}/{week}/{run_id}/{game_id}.parquet   long player draws (Int16 / Float32, zstd)
  data/draws/{season}/{week}/{run_id}/{game_id}.game.parquet  team-level draws
  model.sim_runs, model.proj_games, model.proj_players, model.player_correlations, model.sim_checks

Checks (severity):
  invariant: td_sum, qb_totals, opportunity_totals, usage_shares, mean_points (vs E[drives]*ppd_adj),
             mean_plays (vs E[drives]*plays_per_drive)
  warning:   total_gap_vs_market, spread_gap_vs_market
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import uuid
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import polars as pl

from .. import priors as pr
from ..config import ROOT, load_yaml
from ..db import insert, read_sql
from ..market import edge as market_edge
from . import players as pp
from . import scoring
from .game import GameContext, GameDraws, TeamDraws, TeamPrior, simulate_game

DRAWS_ROOT = ROOT / "data" / "draws"
TEAM_FIELDS = ("drives", "plays", "pass_att", "rush_att", "sacks", "td", "pass_td", "rush_td", "fg",
               "pts", "int")
PLAYER_STATS = ("pass_att", "cmp", "pass_yds", "pass_td", "int", "carries", "rush_yds", "rush_td",
                "targets", "rec", "rec_yds", "rec_td", "fum_lost")


@dataclass
class RunResult:
    run_id: str
    season: int
    week: int
    draws: int
    proj_games: pl.DataFrame
    proj_players: pl.DataFrame
    checks: pl.DataFrame
    correlations: pl.DataFrame = field(default_factory=pl.DataFrame)

    def summary(self) -> str:
        inv = self.checks.filter(pl.col("severity") == "invariant")
        warn = self.checks.filter(pl.col("severity") == "warning")
        return (f"run {self.run_id} {self.season} wk{self.week}: {self.proj_games.height} games, "
                f"{self.draws} draws; invariants {int(inv['passed'].sum())}/{inv.height} passed; "
                f"warnings {int((~warn['passed']).sum())}/{warn.height} flagged")


# ----------------------------------------------------------------------------- inputs

def load_games(season: int, week: int) -> pl.DataFrame:
    """Regular-season games for the week with the latest market snapshot (fallback: schedules).

    Deliberately does not select result/total: the simulator never sees outcomes.
    """
    return read_sql(
        """
        select s.game_id, s.season, s.week, s.home_team, s.away_team, s.home_rest, s.away_rest,
               s.roof, s.wind, s.location,
               coalesce(m.spread_line, s.spread_line)::float8 as market_spread,
               coalesce(m.total_line, s.total_line)::float8 as market_total
        from raw.schedules s
        left join model.market_lines_latest m on m.game_id = s.game_id
        where s.season = %s and s.week = %s and s.game_type = 'REG'
        order by s.game_id
        """,
        (season, week),
    )


def qb_channel(priors: pr.Priors, team: str) -> tuple[float, float]:
    """(qb_pass_factor, qb_att_share) for the team's expected starter; neutral when unknown."""
    if priors.qb.is_empty():
        return 1.0, 1.0
    row = priors.qb.filter(pl.col("team") == team)
    if row.is_empty():
        return 1.0, 1.0
    r = row.row(0, named=True)
    return float(r["qb_pass_factor"]), float(r["qb_att_share"])


def team_prior(priors: pr.Priors, team: str, cfg: dict) -> TeamPrior:
    row = priors.team.teams.filter(pl.col("team") == team)
    if row.is_empty():
        d = {k: priors.team.league[k] for k in priors.team.league}
    else:
        d = row.row(0, named=True)
    d["team"] = team
    factor, _ = qb_channel(priors, team)
    d["off_ppd"] = d["off_ppd"] * factor ** float(cfg["priors"].get("qb_ppd_elasticity", 0.6))
    return TeamPrior.from_row(d)


def qb_adjusted_efficiency(eff: pl.DataFrame, factor: float) -> pl.DataFrame:
    """Receiver rates were measured under the team's lookback QB play; rescale to the starter."""
    if factor == 1.0 or eff.is_empty():
        return eff
    return eff.with_columns(
        (pl.col("yds_per_rec") * factor).alias("yds_per_rec"),
        (pl.col("yds_per_target") * factor).alias("yds_per_target"),
        (pl.col("catch_rate") * factor ** 0.5).clip(0.2, 0.95).alias("catch_rate"),
    )


def game_context(g: dict, cfg: dict) -> GameContext:
    return GameContext(
        home_field_pts=float(cfg["team"].get("home_field_pts", 1.5)),
        rest_diff_days=int((g.get("home_rest") or 7) - (g.get("away_rest") or 7)),
        wind_mph=float(g.get("wind") or 0.0),
        roof=g.get("roof") or "outdoors",
        neutral_site=g.get("location") == "Neutral",
    )


def game_rng(seed: int, game_id: str) -> np.random.Generator:
    return np.random.default_rng([seed, zlib.crc32(game_id.encode())])


# ----------------------------------------------------------------------------- one game

def _game_frame(d: GameDraws) -> pl.DataFrame:
    cols = {"draw_no": np.arange(d.home.pts.shape[0], dtype=np.int32)}
    for side, t in (("home", d.home), ("away", d.away)):
        for f in TEAM_FIELDS:
            cols[f"{side}_{f}"] = getattr(t, f).astype(np.int16)
    return pl.DataFrame(cols)


def _player_frame(p: pp.PlayerDraws, fpts: dict[str, np.ndarray]) -> pl.DataFrame:
    P, n = p.targets.shape
    cols = {
        "draw_no": np.tile(np.arange(n, dtype=np.int32), P),
        "player_id": np.repeat(np.array(p.player_ids, dtype=object), n),
    }
    for s in PLAYER_STATS:
        cols[s] = getattr(p, s).astype(np.int16).ravel()
    for site in ("dk", "fd", "ppr"):
        cols[f"fpts_{site}"] = fpts[site].astype(np.float32).ravel()
    return pl.DataFrame(cols)


def _dst_frame(team: str, n: int, dst_pts: np.ndarray) -> pl.DataFrame:
    cols = {"draw_no": np.arange(n, dtype=np.int32),
            "player_id": np.repeat(np.array([f"{team}_DST"], dtype=object), n)}
    for s in PLAYER_STATS:
        cols[s] = np.zeros(n, dtype=np.int16)
    for site in ("dk", "fd", "ppr"):
        cols[f"fpts_{site}"] = dst_pts.astype(np.float32)
    return pl.DataFrame(cols)


KICKER_STATS = ("fg_0_39", "fg_40_49", "fg_50_plus", "xp")


def kicker_projection(t: TeamDraws, kicker_id: str, game_id: str, mix: list[float], rules: dict,
                      rng: np.random.Generator) -> tuple[dict, pl.DataFrame, np.ndarray]:
    """The team's kicker from its own draws: every made FG (split by `mix`) and XP, nothing else.

    Returns (proj_players row, parquet frame, DK points per draw). `rng` is the kicker's own
    stream, so adding kickers leaves every other draw of the game unchanged.
    """
    n = t.fg.shape[0]
    xp = np.asarray(t.xp_made if t.xp_made is not None else np.zeros(n), dtype=np.int64)
    short, mid, long_ = scoring.split_fg_by_distance(t.fg, mix, rng)
    stats = {"fg_0_39": short, "fg_40_49": mid, "fg_50_plus": long_, "xp": xp}
    pts = scoring.score_kicker(stats, rules)
    fg = np.asarray(t.fg, dtype=np.int64)
    row = {
        "player_id": kicker_id, "game_id": game_id, "team": t.team, "position": "K",
        "stat_summary": {"fg": _summarize("fg", fg), "xp": _summarize("xp", xp),
                         **{k: _summarize(k, v) for k, v in stats.items() if k != "xp"},
                         "fpts_ppr": _summarize("fpts_ppr", pts["ppr"])},
        "fpts_dk_mean": float(pts["dk"].mean()), "fpts_dk_sd": float(pts["dk"].std()),
        "fpts_fd_mean": float(pts["fd"].mean()), "fpts_fd_sd": float(pts["fd"].std()),
    }
    cols = {"draw_no": np.arange(n, dtype=np.int32),
            "player_id": np.repeat(np.array([kicker_id], dtype=object), n)}
    for s_ in PLAYER_STATS:
        cols[s_] = np.zeros(n, dtype=np.int16)
    for k in KICKER_STATS:
        cols[k] = stats[k].astype(np.int16)
    for site in ("dk", "fd", "ppr"):
        cols[f"fpts_{site}"] = pts[site].astype(np.float32)
    return row, pl.DataFrame(cols), pts["dk"]


DEFENDER_STATS = ("sacks", "int", "fum_rec")


def defender_projection(dd: pp.DefenderDraws, game_id: str, rules: dict, taken: set[str],
                        ) -> tuple[list[dict], pl.DataFrame, dict[str, np.ndarray]]:
    """proj_players rows, parquet frame and DK points per draw for one team's defenders.

    Offensive stat columns are zero (defender `int` is not a thrown interception), so props
    and offense readers never pick them up. Ids already projected on offense are skipped.
    """
    n = dd.sacks.shape[1]
    rows, frames, dk = [], [], {}
    for i, pid in enumerate(dd.player_ids):
        if pid in taken:
            continue
        stats = dd.stats(i)
        pts = scoring.score_defender(stats, rules).astype(float)
        dk[pid] = pts
        rows.append({
            "player_id": pid, "game_id": game_id, "team": dd.team, "position": dd.positions[i],
            "stat_summary": {**{k: _summarize(k, stats[k]) for k in DEFENDER_STATS},
                             "fpts_ppr": _summarize("fpts_ppr", pts)},
            "fpts_dk_mean": float(pts.mean()), "fpts_dk_sd": float(pts.std()),
            "fpts_fd_mean": float(pts.mean()), "fpts_fd_sd": float(pts.std()),
        })
        cols = {"draw_no": np.arange(n, dtype=np.int32),
                "player_id": np.repeat(np.array([pid], dtype=object), n)}
        for s in PLAYER_STATS:
            cols[s] = np.zeros(n, dtype=np.int16)
        for site in ("dk", "fd", "ppr"):
            cols[f"fpts_{site}"] = pts.astype(np.float32)
        frames.append(pl.DataFrame(cols))
    frame = pl.concat(frames) if frames else pl.DataFrame()
    return rows, frame, dk


def _histogram(arr: np.ndarray, n_bins: int = 20) -> dict:
    counts, edges = np.histogram(arr, bins=n_bins)
    return {"bins": [round(float(x), 4) for x in edges], "counts": [int(c) for c in counts]}


def _summarize(name: str, arr: np.ndarray) -> dict:
    del name
    q = np.percentile(arr, [10, 25, 50, 90])
    return {"mean": round(float(arr.mean()), 3), "sd": round(float(arr.std()), 3),
            "p10": float(q[0]), "p25": float(q[1]), "p50": float(q[2]), "p90": float(q[3]),
            "hist": _histogram(arr)}


BOOM_MULT = 3.0
BUST_MULT = 1.0


def dk_rates(dk: np.ndarray, salary: float | None) -> dict:
    """DK p10/p90 plus boom/bust shares. Boom = DK >= 3 x salary/1000; bust = DK < 1 x salary/1000.

    Boom and bust are None without a salary (never a guessed value).
    """
    arr = np.asarray(dk, dtype=float)
    p10, p90 = np.percentile(arr, [10, 90])
    out: dict = {"dk_p10": float(p10), "dk_p90": float(p90), "boom_rate": None, "bust_rate": None}
    if salary:
        value = float(salary) / 1000.0
        out["boom_rate"] = float((arr >= BOOM_MULT * value).mean())
        out["bust_rate"] = float((arr < BUST_MULT * value).mean())
    return out


def load_dk_salaries(season: int, week: int) -> dict[str, float]:
    """Classic-slate DK salary by player_id for the week. Empty when no CSV is loaded.

    Classic slates share one salary per player, so the max over slates is that salary.
    """
    df = read_sql(
        "select player_id, max(salary)::float8 as salary from raw.dk_salaries "
        "where slate_id like %s and slate_id not like %s and player_id is not null "
        "and salary is not null group by player_id",
        (f"{season}_{week:02d}_%", "%showdown"),
    )
    return {r["player_id"]: r["salary"] for r in df.to_dicts()}


def _team_checks(t: TeamDraws, p: pp.PlayerDraws | None, usage: pl.DataFrame, d: GameDraws,
                 side: str, prior: TeamPrior, game_id: str, cfg: dict,
                 target_rate: float = 1.0) -> list[dict]:
    base = {"game_id": game_id, "team": t.team}
    out = []

    def add(name, value, threshold, passed, severity="invariant", detail=None):
        out.append({**base, "check_name": name, "value": float(value), "threshold": float(threshold),
                    "passed": bool(passed), "severity": severity, "detail": detail})

    # (4) usage shares
    if usage.is_empty():
        add("usage_shares", 1.0, 1e-3, False, detail="no players with history on roster")
    else:
        dev = max(abs(float(usage[c].sum()) - 1.0) for c in pp.SHARE_COLS)
        add("usage_shares", dev, 1e-3, dev <= 1e-3)
        add("one_qb1", float(usage["is_qb1"].sum()), 1, int(usage["is_qb1"].sum()) == 1)
    if p is not None:
        # (1) player TDs == team TDs in every draw
        ok = ((p.rec_td.sum(0) == t.pass_td) & (p.rush_td.sum(0) == t.rush_td)).mean()
        add("td_sum", ok, 1.0, ok == 1.0)
        # (2) passer totals (QB1 + QB2) == receiver sums and team pass_att
        if p.pass_att.any():
            ok = ((p.pass_att.sum(0) == t.pass_att) & (p.pass_yds.sum(0) == p.rec_yds.sum(0))
                  & (p.cmp.sum(0) == p.rec.sum(0)) & (p.pass_td.sum(0) == p.rec_td.sum(0))
                  & (p.int.sum(0) == t.int)).mean()
            add("qb_totals", ok, 1.0, ok == 1.0)
        # With untargeted attempts (throwaways, spikes) receivers split Bin(pass_att, rate), so
        # their targets sum to at most pass_att; carries always sum to rush_att exactly.
        tgt_sum = p.targets.sum(0)
        tgt_ok = (tgt_sum == t.pass_att) if target_rate >= 1.0 else (tgt_sum <= t.pass_att)
        ok = (tgt_ok & (p.carries.sum(0) == t.rush_att)).mean()
        add("opportunity_totals", ok, 1.0, ok == 1.0)
    # (5) mean points vs E[drives] * ppd_adj; (6) mean plays vs E[drives] * plays_per_drive
    exp_pts = d.drives_mean * d.ppd_adj[side]
    add("mean_points", abs(t.pts.mean() - exp_pts), 1.5, abs(t.pts.mean() - exp_pts) <= 1.5,
        detail=f"mean={t.pts.mean():.2f} expected={exp_pts:.2f}")
    exp_plays = d.drives_mean * prior.plays_per_drive
    add("mean_plays", abs(t.plays.mean() - exp_plays), 2.0, abs(t.plays.mean() - exp_plays) <= 2.0,
        detail=f"mean={t.plays.mean():.1f} expected={exp_plays:.1f}")
    return out


def simulate_one(g: dict, priors: pr.Priors, cfg: dict, rules: dict, n: int, seed: int,
                 out_dir: Path, salaries: dict[str, float] | None = None,
                 ) -> tuple[dict, list[dict], list[dict], pl.DataFrame]:
    """Returns (proj_game row, proj_player rows, check rows, correlation frame)."""
    salaries = salaries or {}
    game_id = g["game_id"]
    home, away = g["home_team"], g["away_team"]
    rng = game_rng(seed, game_id)
    hp, ap = team_prior(priors, home, cfg), team_prior(priors, away, cfg)
    ratings = getattr(priors, "elo", {}) or {}
    elo_margin = float(ratings.get(home, 0.0)) - float(ratings.get(away, 0.0))
    d = simulate_game(hp, ap, game_context(g, cfg), n, rng, cfg, priors.team.league,
                      elo_margin=elo_margin)

    frames, proj_players, checks = [], [], []
    fpts_dk: dict[str, np.ndarray] = {}
    pdraws: dict[str, pp.PlayerDraws | None] = {}
    sides = (("home", d.home, hp), ("away", d.away, ap))
    for side, t, prior in sides:
        factor, att_share = qb_channel(priors, t.team)
        usage = priors.usage.filter(pl.col("team") == t.team).with_columns(pl.lit(att_share).alias("qb_att_share"))
        if att_share >= 1.0 and "is_qb2" in usage.columns:
            keep = (~pl.col("is_qb2").fill_null(False)).cast(pl.Float64)
            usage = usage.with_columns(
                (pl.col("carry_share") * keep).alias("carry_share"),
                (pl.col("rz_carry_share") * keep).alias("rz_carry_share"),
            ).with_columns(
                [(pl.col(c) / pl.col(c).sum()).fill_nan(0.0).alias(c)
                 for c in ("carry_share", "rz_carry_share")]
            )
        eff = qb_adjusted_efficiency(priors.efficiency.filter(pl.col("player_id").is_in(usage["player_id"])), factor)
        if usage.is_empty():
            raise ValueError(f"{game_id}: no usage priors for {t.team}")
        target_rate = float(getattr(priors, "target_rate", 1.0))
        p = pp.allocate(t, usage, eff, cfg, rng, target_rate=target_rate)
        pdraws[t.team] = p
        checks += _team_checks(t, p, usage, d, side, prior, game_id, cfg, target_rate=target_rate)
        fp = {"dk": np.empty_like(p.rec_yds, dtype=float), "fd": np.empty_like(p.rec_yds, dtype=float),
              "ppr": np.empty_like(p.rec_yds, dtype=float)}
        for i, pid in enumerate(p.player_ids):
            s = scoring.score_offense(p.stats(i), rules)
            for site, arr in fp.items():
                arr[i] = s[site]
            fpts_dk[pid] = s["dk"]
            proj_players.append({
                "player_id": pid, "game_id": game_id, "team": t.team, "position": p.positions[i],
                "stat_summary": {**{k: _summarize(k, p.stats(i)[k]) for k in
                                    ("pass_yds", "pass_td", "int", "rush_yds", "rush_td", "rec",
                                     "rec_yds", "rec_td")},
                                 "pass_att": _summarize("pass_att", p.pass_att[i]),
                                 "targets": _summarize("targets", p.targets[i]),
                                 "carries": _summarize("carries", p.carries[i]),
                                 "fpts_ppr": _summarize("fpts_ppr", s["ppr"])},
                "fpts_dk_mean": float(s["dk"].mean()), "fpts_dk_sd": float(s["dk"].std()),
                "fpts_fd_mean": float(s["fd"].mean()), "fpts_fd_sd": float(s["fd"].std()),
                **dk_rates(s["dk"], salaries.get(pid)),
            })
        frames.append(_player_frame(p, fp))
    # DST for each side from the opponent's draws
    for (side, t, _), (_, opp, _) in ((sides[0], sides[1]), (sides[1], sides[0])):
        dst = scoring.score_dst(pp.dst_stats(opp, pdraws.get(opp.team)), rules)
        pid = f"{t.team}_DST"
        fpts_dk[pid] = dst
        proj_players.append({
            "player_id": pid, "game_id": game_id, "team": t.team, "position": "DST",
            "stat_summary": {"pts_allowed": _summarize("pts_allowed", opp.pts),
                             "sacks": _summarize("sacks", opp.sacks), "int": _summarize("int", opp.int),
                             "fpts_ppr": _summarize("fpts_ppr", dst)},
            "fpts_dk_mean": float(dst.mean()), "fpts_dk_sd": float(dst.std()),
            "fpts_fd_mean": float(dst.mean()), "fpts_fd_sd": float(dst.std()),
            **dk_rates(dst, salaries.get(pid)),
        })
        frames.append(_dst_frame(t.team, n, dst))

    # Kicker for each side from its own FG/XP draws (own rng stream; other draws unchanged)
    kicking = getattr(priors, "kicking", None) or {}
    kickers, mix = kicking.get("kickers") or {}, kicking.get("fg_mix")
    krng = game_rng(seed, f"{game_id}:K")
    for _, t, _ in sides:
        kid = kickers.get(t.team)
        if kid is None or not mix:
            checks.append({"game_id": game_id, "team": t.team, "check_name": "kicker_projected",
                           "value": 0.0, "threshold": 1.0, "passed": False, "severity": "warning",
                           "detail": "no single active kicker" if mix else "no FG distance history"})
            continue
        row, kframe, kdk = kicker_projection(t, kid, game_id, mix, rules, krng)
        row.update(dk_rates(kdk, salaries.get(kid)))
        fpts_dk[kid] = kdk
        proj_players.append(row)
        frames.append(kframe)

    # Defenders split the opponent's sacks, ints and fumbles lost (own rng stream; other draws unchanged)
    shares = getattr(priors, "defense", None)
    shares = shares if isinstance(shares, pl.DataFrame) else pl.DataFrame()
    drng = game_rng(seed, f"{game_id}:DEF")
    def_dk: dict[str, np.ndarray] = {}
    for (_, t, _), (_, opp, _) in ((sides[0], sides[1]), (sides[1], sides[0])):
        dd = pp.allocate_defense(t.team, opp, pdraws.get(opp.team), shares, cfg, drng)
        if dd is None:
            checks.append({"game_id": game_id, "team": t.team, "check_name": "defenders_projected",
                           "value": 0.0, "threshold": 1.0, "passed": False, "severity": "warning",
                           "detail": "no defender shares"})
            continue
        rows, dframe, dk = defender_projection(dd, game_id, rules, set(fpts_dk))
        proj_players += rows
        if dframe.height:
            frames.append(dframe)
        top = int(cfg["players"].get("defender_corr_top", 6))
        for pid in sorted(dk, key=lambda k: -float(dk[k].mean()))[:top]:
            def_dk[pid] = dk[pid]

    # parquet
    out_dir.mkdir(parents=True, exist_ok=True)
    ppath = out_dir / f"{game_id}.parquet"
    gpath = out_dir / f"{game_id}.game.parquet"
    pl.concat(frames, how="diagonal").write_parquet(ppath, compression="zstd")
    _game_frame(d).write_parquet(gpath, compression="zstd")
    rel = str(ppath.relative_to(ROOT))
    for row in proj_players:
        row["draws_path"] = rel

    # game summary + market-gap warnings
    margin = d.home.pts - d.away.pts
    total = d.home.pts + d.away.pts
    ms, mt = g.get("market_spread"), g.get("market_total")
    fair_spread, fair_total = float(np.median(margin)), float(np.median(total))
    proj_game = {
        "game_id": game_id, "fair_spread": fair_spread, "fair_total": fair_total,
        "mean_spread": float(margin.mean()), "mean_total": float(total.mean()),
        "home_win_prob": float((margin > 0).mean() + 0.5 * (margin == 0).mean()),
        "p_home_cover_market": None if ms is None else float((margin > ms).mean() + 0.5 * (margin == ms).mean()),
        "p_over_market": None if mt is None else float((total > mt).mean() + 0.5 * (total == mt).mean()),
        "market_spread": ms, "market_total": mt, "draws_path": str(gpath.relative_to(ROOT)),
        "line_grid": json.dumps(market_edge.build_line_grid(margin, total)),
    }
    for name, fair, mkt, thr in (("spread_gap_vs_market", fair_spread, ms, cfg["checks"]["max_spread_gap_vs_market"]),
                                 ("total_gap_vs_market", fair_total, mt, cfg["checks"]["max_total_gap_vs_market"])):
        if mkt is not None:
            gap = abs(fair - float(mkt))
            checks.append({"game_id": game_id, "team": None, "check_name": name, "value": gap,
                           "threshold": float(thr), "passed": gap <= thr, "severity": "warning",
                           "detail": f"fair={fair:.1f} market={float(mkt):.1f}"})

    # within-game correlations on DK points; defender-defender pairs are not stored
    ids = list(fpts_dk) + list(def_dk)
    m = np.vstack([fpts_dk[i] for i in fpts_dk] + [def_dk[i] for i in def_dk])
    is_def = np.array([False] * len(fpts_dk) + [True] * len(def_dk))
    sd = m.std(axis=1)
    keep = sd > 0
    corr_rows = []
    if keep.sum() >= 2:
        c = np.corrcoef(m[keep])
        kid = [i for i, k in zip(ids, keep) if k]
        kdef = is_def[keep]
        iu = np.triu_indices(len(kid), k=1)
        corr_rows = [{"player_id_a": kid[a], "player_id_b": kid[b], "corr_dk": float(c[a, b])}
                     for a, b in zip(*iu) if not (kdef[a] and kdef[b])]
    corr = pl.DataFrame(corr_rows, schema={"player_id_a": pl.Utf8, "player_id_b": pl.Utf8, "corr_dk": pl.Float64})
    return proj_game, proj_players, checks, corr


# ----------------------------------------------------------------------------- run

def _git_sha() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                                       text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _config_hash() -> str:
    h = hashlib.sha256()
    for name in ("sim.yaml", "scoring.yaml"):
        h.update((ROOT / "config" / name).read_bytes())
    return h.hexdigest()[:16]


def run(season: int, week: int, draws: int | None = None, seed: int | None = None,
        note: str | None = None, persist: bool = True, priors: pr.Priors | None = None) -> RunResult:
    cfg = load_yaml("sim.yaml")
    rules = load_yaml("scoring.yaml")
    n = int(draws or cfg["draws_per_game"])
    seed = int(cfg["seed"] if seed is None else seed)
    run_id = str(uuid.uuid4())
    games = load_games(season, week)
    if games.is_empty():
        raise ValueError(f"no REG games in raw.schedules for {season} week {week}")
    priors = priors or pr.build(season, week)
    out_dir = DRAWS_ROOT / str(season) / str(week) / run_id

    salaries = load_dk_salaries(season, week)
    pg, ppl, chk, corrs = [], [], [], []
    try:
        for g in games.iter_rows(named=True):
            a, b, c, d = simulate_one(g, priors, cfg, rules, n, seed, out_dir, salaries)
            pg.append(a)
            ppl += b
            chk += c
            corrs.append(d)
        slate_n = games.height
        game_ids = games["game_id"].to_list()
        n_game_files = sum(1 for gid in game_ids if (out_dir / f"{gid}.game.parquet").is_file())
        n_player_files = sum(1 for gid in game_ids if (out_dir / f"{gid}.parquet").is_file())
        off_games = {row["game_id"] for row in ppl if row.get("position") not in pp.NON_OFFENSE_POSITIONS}
        n_player_games = len(off_games)
        chk.append({"game_id": None, "team": None, "check_name": "games_complete",
                    "value": float(n_game_files), "threshold": float(slate_n),
                    "passed": n_game_files == slate_n, "severity": "invariant",
                    "detail": f"{n_game_files}/{slate_n} game parquet files"})
        chk.append({"game_id": None, "team": None, "check_name": "players_complete",
                    "value": float(n_player_games), "threshold": float(slate_n),
                    "passed": n_player_games == slate_n and n_player_files == slate_n,
                    "severity": "invariant",
                    "detail": f"{n_player_games}/{slate_n} games with offensive players; "
                              f"{n_player_files} player parquet files"})
        proj_games = pl.DataFrame(pg).with_columns(pl.lit(run_id).alias("run_id"))
        proj_players = pl.DataFrame(ppl, infer_schema_length=None).with_columns(
            pl.lit(run_id).alias("run_id"), pl.col("stat_summary").map_elements(json.dumps, return_dtype=pl.Utf8)
        )
        checks = pl.DataFrame(chk, schema={"game_id": pl.Utf8, "team": pl.Utf8, "check_name": pl.Utf8,
                                           "value": pl.Float64, "threshold": pl.Float64, "passed": pl.Boolean,
                                           "severity": pl.Utf8, "detail": pl.Utf8}) \
            .with_columns(pl.lit(run_id).alias("run_id"))
        corr = pl.concat(corrs).with_columns(pl.lit(run_id).alias("run_id"))

        if persist:
            insert(pl.DataFrame({"run_id": [run_id], "season": [season], "week": [week],
                                 "config_hash": [_config_hash()], "git_sha": [_git_sha()],
                                 "draws_per_game": [n], "note": [note]}), "model.sim_runs")
            from ..outputs.team_inputs import persist_snapshot
            persist_snapshot(run_id, priors, cfg)
            insert(proj_games, "model.proj_games")
            insert(proj_players, "model.proj_players")
            insert(corr, "model.player_correlations")
            insert(checks, "model.sim_checks")
        return RunResult(run_id, season, week, n, proj_games, proj_players, checks, corr)
    except Exception:
        if out_dir.exists():
            shutil.rmtree(out_dir, ignore_errors=True)
        raise
