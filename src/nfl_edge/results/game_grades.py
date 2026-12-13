"""Per-game divergence grades, statistical edge/fade audits, and market-free calibration.

Populates:
  - model.game_grades (one row per kickoff-locked graded game)
  - model.edge_calibration_audit (season slices with Wilson 95% hit CIs and game-cluster
    bootstrap 95% ROI CIs for both sim and exact opposite-side fade prices)

Calibration boundary:
  `fit_edge_shrink` reads ONLY `(model_prob, outcome)` pairs from graded weeks strictly before
  the target week (`season < S OR (season = S AND week < W)`). It never reads `market_prob`,
  `close_line`, `edge`, or any odds/line column.
"""
from __future__ import annotations

from datetime import datetime
from math import log, sqrt
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import polars as pl
from scipy.optimize import minimize_scalar

from ..config import ROOT, load_yaml
from ..db import read_sql, replace_where, upsert
from ..market.edge import decimal_odds, kelly

ET = ZoneInfo("America/New_York")
OUT = ROOT / "output"

GAME_GRADES_KEY = ["game_id"]
GAME_GRADES_SCHEMA = {
    "game_id": pl.Utf8,
    "run_id": pl.Utf8,
    "season": pl.Int64,
    "week": pl.Int64,
    "home_team": pl.Utf8,
    "away_team": pl.Utf8,
    "sim_spread": pl.Float64,
    "market_spread": pl.Float64,
    "actual_margin": pl.Float64,
    "sim_total": pl.Float64,
    "market_total": pl.Float64,
    "actual_total": pl.Float64,
    "spread_gap": pl.Float64,
    "total_gap": pl.Float64,
    "spread_err": pl.Float64,
    "total_err": pl.Float64,
    "market_spread_err": pl.Float64,
    "market_total_err": pl.Float64,
    "max_edge_pct": pl.Float64,
    "graded_at": pl.Datetime("us", "America/New_York"),
}

AUDIT_SCHEMA = {
    "season": pl.Int64,
    "edge_bucket": pl.Utf8,
    "market_type": pl.Utf8,
    "price_band": pl.Utf8,
    "n": pl.Int64,
    "wins": pl.Int64,
    "losses": pl.Int64,
    "hit_rate": pl.Float64,
    "hit_ci_lo": pl.Float64,
    "hit_ci_hi": pl.Float64,
    "sim_roi": pl.Float64,
    "sim_roi_ci_lo": pl.Float64,
    "sim_roi_ci_hi": pl.Float64,
    "fade_wins": pl.Int64,
    "fade_losses": pl.Int64,
    "fade_roi": pl.Float64,
    "fade_roi_ci_lo": pl.Float64,
    "fade_roi_ci_hi": pl.Float64,
    "significant": pl.Boolean,
    "weeks_included": pl.Int64,
    "computed_at": pl.Datetime("us", "America/New_York"),
}

Z_95 = 1.959963984540054
PROB_EPS = 1e-4


# ----------------------------------------------------------------------------- statistical helpers
def wilson_ci(wins: int, n: int, z: float = Z_95) -> tuple[float | None, float | None]:
    """95% Wilson score interval for a binomial proportion."""
    if n <= 0:
        return None, None
    p = float(wins) / float(n)
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = z * sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n) / denom
    return max(0.0, center - half), min(1.0, center + half)


def game_cluster_roi_ci(
    game_pnls: dict[str, list[float]] | list[list[float]],
    n_boot: int = 4000,
    seed: int = 2026,
) -> tuple[float | None, float | None]:
    """95% bootstrap CI resampling by game cluster so within-game bets stay coupled."""
    clusters = list(game_pnls.values()) if isinstance(game_pnls, dict) else list(game_pnls)
    clusters = [c for c in clusters if len(c) > 0]
    g = len(clusters)
    if g == 0:
        return None, None
    sums = np.array([float(sum(c)) for c in clusters], dtype=float)
    counts = np.array([len(c) for c in clusters], dtype=float)
    if g == 1:
        roi = float(sums[0] / counts[0])
        return roi, roi
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, g, size=(n_boot, g))
    boot_roi = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    return float(np.quantile(boot_roi, 0.025)), float(np.quantile(boot_roi, 0.975))


def _bucket_for_edge(edge: float) -> str:
    if edge >= 0.08:
        return "8%+"
    if edge >= 0.03:
        return "3-8%"
    return "0-3%"


def _price_band(price: float | None) -> str:
    if price is None:
        return "unknown"
    p = int(price)
    if p >= 150:
        return "+150+"
    if p > 0:
        return "plus"
    return "favorite"


def build_audit_rows(
    season: int,
    bet_rows: list[dict],
    now: datetime | None = None,
    n_boot: int = 4000,
    seed: int = 2026,
) -> list[dict]:
    """Compute hit-rate and game-cluster ROI 95% CIs across edge buckets, markets, and price bands."""
    now = now or datetime.now(ET)
    valid = [
        r for r in bet_rows
        if r.get("outcome") is not None and r.get("edge") is not None and float(r["edge"]) > 0
    ]
    if not valid:
        return []

    slices: list[tuple[str, str, str, list[dict]]] = []
    for bucket in ("0-3%", "3-8%", "8%+"):
        b_rows = [r for r in valid if _bucket_for_edge(float(r["edge"])) == bucket]
        for mt in ("spread", "total", "moneyline"):
            m_rows = [r for r in b_rows if r.get("market_type") == mt]
            if m_rows:
                slices.append((bucket, mt, "all", m_rows))
                if mt == "moneyline":
                    for band in ("+150+", "plus", "favorite"):
                        p_rows = [r for r in m_rows if _price_band(r.get("price")) == band]
                        if p_rows:
                            slices.append((bucket, mt, band, p_rows))
        if b_rows:
            slices.append((bucket, "all", "all", b_rows))

    strong = [r for r in valid if float(r["edge"]) >= 0.03]
    for mt in ("spread", "total", "moneyline"):
        m_rows = [r for r in strong if r.get("market_type") == mt]
        if m_rows:
            slices.append(("all_strong", mt, "all", m_rows))
    if strong:
        slices.append(("all_strong", "all", "all", strong))
    slices.append(("all", "all", "all", valid))

    out: list[dict] = []
    for i, (bucket, mt, band, rows) in enumerate(slices):
        n = len(rows)
        wins = sum(1 for r in rows if int(r["outcome"]) == 1)
        losses = sum(1 for r in rows if int(r["outcome"]) == 0)
        hit_rate = wins / n if n else None
        hit_lo, hit_hi = wilson_ci(wins, n)

        sim_clusters: dict[str, list[float]] = {}
        fade_clusters: dict[str, list[float]] = {}
        fade_vals: list[float] = []
        fade_wins = 0
        fade_losses = 0
        for r in rows:
            gid = str(r["game_id"])
            sim_clusters.setdefault(gid, []).append(float(r["pnl"]))
            if r.get("fade_pnl") is not None and r.get("fade_outcome") is not None:
                fpnl = float(r["fade_pnl"])
                fout = int(r["fade_outcome"])
                fade_vals.append(fpnl)
                fade_clusters.setdefault(gid, []).append(fpnl)
                if fout == 1:
                    fade_wins += 1
                elif fout == 0:
                    fade_losses += 1

        sim_roi = float(np.mean([float(r["pnl"]) for r in rows])) if rows else None
        sim_lo, sim_hi = game_cluster_roi_ci(sim_clusters, n_boot=n_boot, seed=seed + i)
        fade_roi = float(np.mean(fade_vals)) if fade_vals else None
        fade_lo, fade_hi = game_cluster_roi_ci(fade_clusters, n_boot=n_boot, seed=seed + 1000 + i)

        sig_sim = sim_lo is not None and sim_hi is not None and (sim_lo > 0.0 or sim_hi < 0.0)
        sig_fade = fade_lo is not None and fade_hi is not None and (fade_lo > 0.0 or fade_hi < 0.0)
        out.append({
            "season": int(season),
            "edge_bucket": bucket,
            "market_type": mt,
            "price_band": band,
            "n": n,
            "wins": wins,
            "losses": losses,
            "hit_rate": hit_rate,
            "hit_ci_lo": hit_lo,
            "hit_ci_hi": hit_hi,
            "sim_roi": sim_roi,
            "sim_roi_ci_lo": sim_lo,
            "sim_roi_ci_hi": sim_hi,
            "fade_wins": fade_wins,
            "fade_losses": fade_losses,
            "fade_roi": fade_roi,
            "fade_roi_ci_lo": fade_lo,
            "fade_roi_ci_hi": fade_hi,
            "significant": bool(sig_sim or sig_fade),
            "weeks_included": len({int(r["week"]) for r in rows}),
            "computed_at": now,
        })
    return out


# ----------------------------------------------------------------------------- market-free calibration
def apply_prob_calibration(prob: float, beta: float) -> float:
    """Temperature-scale a probability in logit space: sigmoid(beta * logit(prob))."""
    p = float(np.clip(prob, PROB_EPS, 1.0 - PROB_EPS))
    z = float(beta) * log(p / (1.0 - p))
    return float(1.0 / (1.0 + np.exp(-z)))


def fit_edge_shrink(rows: list[dict], k_games: float = 60.0) -> float:
    """Fit market-free temperature beta strictly from (model_prob, outcome) history.

    Minimizes log-loss over beta in [0.15, 1.25], then shrinks toward 1.0 by
    n_games / (n_games + k_games). Never inspects market_prob, close_line, or odds.
    """
    valid = [r for r in rows if r.get("model_prob") is not None and r.get("outcome") is not None]
    if not valid:
        return 1.0

    probs = np.clip(np.array([float(r["model_prob"]) for r in valid], dtype=float), PROB_EPS, 1.0 - PROB_EPS)
    y = np.array([float(r["outcome"]) for r in valid], dtype=float)
    logits = np.log(probs / (1.0 - probs))

    def neg_log_lik(beta: float) -> float:
        z = np.clip(beta * logits, -20.0, 20.0)
        p_hat = 1.0 / (1.0 + np.exp(-z))
        p_hat = np.clip(p_hat, PROB_EPS, 1.0 - PROB_EPS)
        return float(-np.mean(y * np.log(p_hat) + (1.0 - y) * np.log(1.0 - p_hat)))

    res = minimize_scalar(neg_log_lik, bounds=(0.15, 1.25), method="bounded")
    beta_hat = float(res.x) if res.success else 1.0

    game_ids = {r.get("game_id") for r in valid if r.get("game_id") is not None}
    n_games = float(len(game_ids)) if game_ids else float(len(valid)) / 6.0
    w = n_games / (n_games + float(k_games)) if (n_games + float(k_games)) > 0 else 0.0
    beta = 1.0 + w * (beta_hat - 1.0)
    return float(np.clip(beta, 0.30, 1.25))


def load_calibration_history(season: int, week: int) -> list[dict]:
    """Load strictly prior (season, week) model_prob + outcome rows. Market columns excluded."""
    df = read_sql(
        """
        select r.ref_id as game_id,
               r.model_prob::float8 as model_prob,
               r.outcome
        from model.results r
        join model.sim_runs sr on sr.run_id = r.run_id
        where (sr.season < %s or (sr.season = %s and sr.week < %s))
          and r.predated_kickoff
          and r.is_last_snapshot
          and r.model_prob is not null
          and r.outcome is not null
        """,
        (season, season, week),
    )
    return df.to_dicts()


def calibration_beta_for_week(season: int, week: int, k_games: float | None = None) -> float:
    """Resolve as-of temperature beta for (season, week)."""
    if k_games is None:
        k_games = float(load_yaml("sim.yaml")["edge"].get("prob_calibration_k_games", 60.0))
    return fit_edge_shrink(load_calibration_history(season, week), k_games=float(k_games))


def walk_forward_validate(
    season: int,
    k_games: float = 60.0,
    min_train_weeks: int = 3,
    kelly_mult: float = 0.25,
) -> dict:
    """Expanding-window out-of-sample check of market-free logit temperature calibration."""
    df = read_sql(
        """
        select sr.week,
               r.ref_id as game_id,
               r.market_type,
               r.side,
               r.model_prob::float8 as model_prob,
               r.market_prob::float8 as market_prob,
               r.edge::float8 as edge,
               r.price,
               coalesce(e.p_push::float8, 0.0) as p_push,
               r.outcome,
               r.pnl::float8 as pnl
        from model.results r
        join model.sim_runs sr on sr.run_id = r.run_id
        left join model.edges e
          on e.run_id = r.run_id
         and e.market_line_id = r.market_line_id
         and e.market_type = r.market_type
         and e.side = r.side
        where sr.season = %s
          and r.predated_kickoff
          and r.is_last_snapshot
          and r.model_prob is not null
          and r.outcome is not null
        order by sr.week, r.ref_id, r.market_type, r.side
        """,
        (season,),
    )
    rows = df.to_dicts()
    weeks = sorted({int(r["week"]) for r in rows})
    if len(weeks) <= min_train_weeks:
        return {
            "weeks_tested": 0,
            "brier_raw": None,
            "brier_cal": None,
            "roi_raw_3pct": None,
            "roi_cal_3pct": None,
            "roi_raw_8pct": None,
            "roi_cal_8pct": None,
            "n_raw_3pct": 0,
            "n_cal_3pct": 0,
            "n_raw_8pct": 0,
            "n_cal_8pct": 0,
            "passed": False,
            "reason": f"only {len(weeks)} graded weeks; need > {min_train_weeks}",
            "weekly": [],
        }

    brier_raw_vals: list[float] = []
    brier_cal_vals: list[float] = []
    raw_3_pnls: list[float] = []
    cal_3_pnls: list[float] = []
    raw_8_pnls: list[float] = []
    cal_8_pnls: list[float] = []
    weekly_rows: list[dict] = []

    for w in weeks[min_train_weeks:]:
        train_rows = [
            {"game_id": r["game_id"], "model_prob": r["model_prob"], "outcome": r["outcome"]}
            for r in rows
            if int(r["week"]) < w
        ]
        beta = fit_edge_shrink(train_rows, k_games=k_games)
        test_rows = [r for r in rows if int(r["week"]) == w]

        w_brier_raw: list[float] = []
        w_brier_cal: list[float] = []
        for r in test_rows:
            p_raw = float(r["model_prob"])
            p_cal = apply_prob_calibration(p_raw, beta)
            y = float(r["outcome"])
            b_r = (p_raw - y) ** 2
            b_c = (p_cal - y) ** 2
            brier_raw_vals.append(b_r)
            brier_cal_vals.append(b_c)
            w_brier_raw.append(b_r)
            w_brier_cal.append(b_c)

            mp = r.get("market_prob")
            price = r.get("price")
            push = float(r.get("p_push") or 0.0)
            if mp is None or price is None:
                continue
            mp_f = float(mp)
            pnl_val = float(r["pnl"]) if r.get("pnl") is not None else (
                (decimal_odds(price) - 1.0) if y == 1.0 else -1.0
            )
            raw_edge = p_raw - mp_f
            cal_edge = p_cal - mp_f
            if raw_edge >= 0.03 and kelly(p_raw, push, float(price), kelly_mult) > 0:
                raw_3_pnls.append(pnl_val)
                if raw_edge >= 0.08:
                    raw_8_pnls.append(pnl_val)
            if cal_edge >= 0.03 and kelly(p_cal, push, float(price), kelly_mult) > 0:
                cal_3_pnls.append(pnl_val)
                if cal_edge >= 0.08:
                    cal_8_pnls.append(pnl_val)

        weekly_rows.append({
            "week": w,
            "beta": beta,
            "n": len(test_rows),
            "brier_raw": float(np.mean(w_brier_raw)),
            "brier_cal": float(np.mean(w_brier_cal)),
        })

    brier_raw = float(np.mean(brier_raw_vals)) if brier_raw_vals else None
    brier_cal = float(np.mean(brier_cal_vals)) if brier_cal_vals else None
    roi_raw_3 = float(np.mean(raw_3_pnls)) if raw_3_pnls else None
    roi_cal_3 = float(np.mean(cal_3_pnls)) if cal_3_pnls else None
    roi_raw_8 = float(np.mean(raw_8_pnls)) if raw_8_pnls else None
    roi_cal_8 = float(np.mean(cal_8_pnls)) if cal_8_pnls else None

    brier_ok = brier_raw is not None and brier_cal is not None and brier_cal < brier_raw
    roi_ok = (
        roi_raw_3 is not None
        and roi_cal_3 is not None
        and roi_cal_3 > roi_raw_3
        and roi_cal_3 > 0.0
    )
    passed = bool(brier_ok and roi_ok)
    if passed:
        reason = "walk-forward improved both Brier and 3%+ flat ROI cleanly (> 0)"
    elif not brier_ok:
        reason = "walk-forward calibration did not lower out-of-sample Brier"
    elif roi_cal_3 is not None and roi_raw_3 is not None and roi_cal_3 <= roi_raw_3:
        reason = (
            f"walk-forward improved Brier ({brier_raw:.4f} -> {brier_cal:.4f}), "
            f"but 3%+ ROI worsened ({roi_raw_3:+.3f} -> {roi_cal_3:+.3f})"
        )
    elif roi_cal_3 is not None and roi_cal_3 <= 0.0:
        reason = (
            f"walk-forward improved Brier ({brier_raw:.4f} -> {brier_cal:.4f}) "
            f"and 3%+ ROI ({roi_raw_3:+.3f} -> {roi_cal_3:+.3f}), "
            f"but calibrated 3%+ flat ROI remains negative ({roi_cal_3:+.3f})"
        )
    else:
        reason = "walk-forward calibration did not improve 3%+ flat ROI"

    return {
        "weeks_tested": len(weekly_rows),
        "brier_raw": brier_raw,
        "brier_cal": brier_cal,
        "roi_raw_3pct": roi_raw_3,
        "roi_cal_3pct": roi_cal_3,
        "roi_raw_8pct": roi_raw_8,
        "roi_cal_8pct": roi_cal_8,
        "n_raw_3pct": len(raw_3_pnls),
        "n_cal_3pct": len(cal_3_pnls),
        "n_raw_8pct": len(raw_8_pnls),
        "n_cal_8pct": len(cal_8_pnls),
        "passed": passed,
        "reason": reason,
        "weekly": weekly_rows,
    }


# ----------------------------------------------------------------------------- drift check
def check_divergence_drift(weekly_rows: list[dict], window: int = 4) -> dict:
    """Flag strictly monotonically increasing divergence over the trailing `window` weeks."""
    ordered = sorted(weekly_rows, key=lambda r: (int(r.get("season", 0)), int(r["week"])))
    if len(ordered) < window:
        return {
            "checked": False,
            "window": window,
            "weeks": [int(r["week"]) for r in ordered],
            "edge_vals": [r.get("mean_max_edge_pct") for r in ordered],
            "spread_gap_vals": [r.get("mean_abs_spread_gap") for r in ordered],
            "edge_increasing": False,
            "spread_gap_increasing": False,
            "drift_increasing": False,
            "message": f"only {len(ordered)} graded weeks; need {window} to check drift",
        }

    tail = ordered[-window:]
    weeks = [int(r["week"]) for r in tail]
    edges = [r.get("mean_max_edge_pct") for r in tail]
    gaps = [r.get("mean_abs_spread_gap") for r in tail]

    edge_inc = (
        all(v is not None for v in edges)
        and all(float(edges[i]) < float(edges[i + 1]) for i in range(len(edges) - 1))
    )
    gap_inc = (
        all(v is not None for v in gaps)
        and all(float(gaps[i]) < float(gaps[i + 1]) for i in range(len(gaps) - 1))
    )
    drift = bool(edge_inc or gap_inc)
    if drift:
        which = []
        if edge_inc:
            which.append("mean_max_edge_pct")
        if gap_inc:
            which.append("mean_abs_spread_gap")
        msg = f"WARNING: monotonically increasing divergence over weeks {weeks} ({', '.join(which)})"
    else:
        msg = f"ok: divergence is non-increasing over trailing {window} weeks {weeks}"

    return {
        "checked": True,
        "window": window,
        "weeks": weeks,
        "edge_vals": [None if v is None else float(v) for v in edges],
        "spread_gap_vals": [None if v is None else float(v) for v in gaps],
        "edge_increasing": edge_inc,
        "spread_gap_increasing": gap_inc,
        "drift_increasing": drift,
        "message": msg,
    }


def _weekly_drift_rows(season: int) -> list[dict]:
    df = read_sql(
        """
        select season, week,
               avg(max_edge_pct)::float8 as mean_max_edge_pct,
               avg(abs(spread_gap))::float8 as mean_abs_spread_gap,
               avg(abs(total_gap))::float8 as mean_abs_total_gap,
               count(*)::int as games
        from model.game_grades
        where season = %s
        group by season, week
        order by season, week
        """,
        (season,),
    )
    return df.to_dicts()


# ----------------------------------------------------------------------------- DB read / write
def _load_game_grade_rows(season: int, week: int | None = None) -> list[dict]:
    week_sql = "and sr.week = %s" if week is not None else ""
    params: tuple = (season, week) if week is not None else (season,)
    df = read_sql(
        f"""
        select r.ref_id as game_id,
               r.run_id::text as run_id,
               sr.season,
               sr.week,
               s.home_team,
               s.away_team,
               p.fair_spread::float8 as sim_spread,
               max(case when r.market_type = 'spread' and r.side = 'home'
                        then r.close_line::float8 end) as market_spread,
               s.result::float8 as actual_margin,
               p.fair_total::float8 as sim_total,
               max(case when r.market_type = 'total' and r.side = 'over'
                        then r.close_line::float8 end) as market_total,
               s.total::float8 as actual_total,
               max(r.edge::float8) as max_edge_pct
        from model.results r
        join model.sim_runs sr on sr.run_id = r.run_id
        join model.proj_games p on p.run_id = r.run_id and p.game_id = r.ref_id
        join raw.schedules s on s.game_id = r.ref_id
        where sr.season = %s
          {week_sql}
          and r.predated_kickoff
          and r.is_last_snapshot
          and s.result is not null
          and s.total is not null
        group by r.ref_id, r.run_id, sr.season, sr.week, s.home_team, s.away_team,
                 p.fair_spread, p.fair_total, s.result, s.total
        order by sr.week, r.ref_id
        """,
        params,
    )
    now = datetime.now(ET)
    out: list[dict] = []
    for row in df.to_dicts():
        ms = row["market_spread"]
        mt = row["market_total"]
        ss = float(row["sim_spread"])
        st = float(row["sim_total"])
        am = float(row["actual_margin"])
        at = float(row["actual_total"])
        out.append({
            "game_id": row["game_id"],
            "run_id": row["run_id"],
            "season": int(row["season"]),
            "week": int(row["week"]),
            "home_team": row["home_team"],
            "away_team": row["away_team"],
            "sim_spread": ss,
            "market_spread": None if ms is None else float(ms),
            "actual_margin": am,
            "sim_total": st,
            "market_total": None if mt is None else float(mt),
            "actual_total": at,
            "spread_gap": None if ms is None else ss - float(ms),
            "total_gap": None if mt is None else st - float(mt),
            "spread_err": ss - am,
            "total_err": st - at,
            "market_spread_err": None if ms is None else float(ms) - am,
            "market_total_err": None if mt is None else float(mt) - at,
            "max_edge_pct": None if row["max_edge_pct"] is None else float(row["max_edge_pct"]),
            "graded_at": now,
        })
    return out


def _load_season_bet_rows(season: int) -> list[dict]:
    df = read_sql(
        """
        select sr.week,
               r.ref_id as game_id,
               r.market_type,
               r.side,
               r.edge::float8 as edge,
               r.price,
               r.outcome,
               r.pnl::float8 as pnl,
               o.outcome as fade_outcome,
               o.pnl::float8 as fade_pnl,
               o.price as fade_price
        from model.results r
        join model.sim_runs sr on sr.run_id = r.run_id
        left join model.results o
          on o.run_id = r.run_id
         and o.market_line_id = r.market_line_id
         and o.market_type = r.market_type
         and o.side <> r.side
        where sr.season = %s
          and r.predated_kickoff
          and r.is_last_snapshot
          and r.edge > 0
          and r.outcome is not null
        order by sr.week, r.ref_id, r.market_type, r.side
        """,
        (season,),
    )
    return df.to_dicts()


def write_audit_report(
    season: int,
    audit_rows: list[dict],
    drift: dict,
    wf: dict,
    n_games: int,
) -> Path:
    OUT.mkdir(exist_ok=True)
    path = OUT / f"edge_audit_{season}.md"
    lines = [
        f"# Edge & Fade Audit {season}",
        "",
        f"Graded pre-kickoff games stored in `model.game_grades`: {n_games}.",
        "",
        "## Divergence drift check",
        "",
        f"- Status: {drift['message']}",
        f"- Trailing weeks: {drift.get('weeks', [])}",
        f"- Mean max edge %: {drift.get('edge_vals', [])}",
        f"- Mean |spread gap|: {drift.get('spread_gap_vals', [])}",
        "",
        "## Walk-forward probability calibration check (market-free)",
        "",
        f"- Weeks tested: {wf.get('weeks_tested', 0)}",
    ]
    if wf.get("brier_raw") is not None:
        lines.extend([
            f"- Brier: raw {wf['brier_raw']:.4f} vs calibrated {wf['brier_cal']:.4f}",
            (
                f"- 3%+ flat ROI: raw {wf['roi_raw_3pct']:+.3f} (n={wf['n_raw_3pct']}) "
                f"vs calibrated {wf['roi_cal_3pct']:+.3f} (n={wf['n_cal_3pct']})"
            ),
            (
                f"- 8%+ flat ROI: raw {wf['roi_raw_8pct']:+.3f} (n={wf['n_raw_8pct']}) "
                f"vs calibrated {wf['roi_cal_8pct']:+.3f} (n={wf['n_cal_8pct']})"
            ),
        ])
    lines.extend([
        f"- Passed gate: {wf.get('passed')} ({wf.get('reason')})",
        "",
        "## Edge & Fade Slices (95% Wilson hit CI, 95% game-cluster bootstrap ROI CI)",
        "",
        "| Bucket | Market | Price | N | W-L | Hit (95% CI) | Sim ROI (95% CI) | Fade W-L | Fade ROI (95% CI) | Sig |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ])
    for r in audit_rows:
        h_ci = (
            f"{r['hit_rate']:.1%} ({r['hit_ci_lo']:.1%}–{r['hit_ci_hi']:.1%})"
            if r["hit_rate"] is not None else "—"
        )
        s_ci = (
            f"{r['sim_roi']:+.3f} ({r['sim_roi_ci_lo']:+.3f}..{r['sim_roi_ci_hi']:+.3f})"
            if r["sim_roi"] is not None and r["sim_roi_ci_lo"] is not None else "—"
        )
        f_ci = (
            f"{r['fade_roi']:+.3f} ({r['fade_roi_ci_lo']:+.3f}..{r['fade_roi_ci_hi']:+.3f})"
            if r["fade_roi"] is not None and r["fade_roi_ci_lo"] is not None else "—"
        )
        lines.append(
            f"| {r['edge_bucket']} | {r['market_type']} | {r['price_band']} | {r['n']} | "
            f"{r['wins']}-{r['losses']} | {h_ci} | {s_ci} | "
            f"{r['fade_wins']}-{r['fade_losses']} | {f_ci} | {r['significant']} |"
        )
    lines.append("")
    path.write_text("\n".join(lines))
    return path


def _sync_audit_and_report(season: int, n_written: int) -> dict:
    bet_rows = _load_season_bet_rows(season)
    audit_rows = build_audit_rows(season, bet_rows)
    n_audit = 0
    if audit_rows:
        audit_df = pl.DataFrame(audit_rows, schema=AUDIT_SCHEMA)
        n_audit = replace_where(audit_df, "model.edge_calibration_audit", "season", int(season))
    weekly = _weekly_drift_rows(season)
    drift = check_divergence_drift(weekly)
    k_games = float(load_yaml("sim.yaml")["edge"].get("prob_calibration_k_games", 60.0))
    wf = walk_forward_validate(season, k_games=k_games)
    total_games = sum(int(r["games"]) for r in weekly)
    report_path = write_audit_report(season, audit_rows, drift, wf, total_games)
    return {
        "games_written": n_written,
        "games_total": total_games,
        "audit_rows": n_audit,
        "drift": drift,
        "walk_forward": wf,
        "report_path": str(report_path),
    }


def refresh_week(season: int, week: int) -> dict:
    """Upsert `model.game_grades` for one week, then refresh season audit + drift check."""
    rows = _load_game_grade_rows(season, week=week)
    n_written = 0
    if rows:
        df = pl.DataFrame(rows, schema=GAME_GRADES_SCHEMA)
        n_written = upsert(df, "model.game_grades", GAME_GRADES_KEY)
    return _sync_audit_and_report(season, n_written)


def backfill_season(season: int) -> dict:
    """Populate `model.game_grades` for all graded pre-kickoff weeks in `season`."""
    rows = _load_game_grade_rows(season, week=None)
    n_written = 0
    if rows:
        df = pl.DataFrame(rows, schema=GAME_GRADES_SCHEMA)
        n_written = upsert(df, "model.game_grades", GAME_GRADES_KEY)
    return _sync_audit_and_report(season, n_written)
