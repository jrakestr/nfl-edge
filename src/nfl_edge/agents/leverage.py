"""Edge-weighted fantasy points. Report-only until a backtest clears the calibration gate.

edge_score = (our_projection - market_implied) / salary_k
leverage   = edge_score * (1 - projected_ownership)
points     = our_projection + λ * leverage
"""
from __future__ import annotations

# cash / balanced / gpp. Not wired into constructions.json.
LAMBDAS = {"cash": 0.0, "balanced": 0.5, "gpp": 1.5}


def edge_score(our_projection: float, market_implied: float, salary: float) -> float | None:
    salary_k = float(salary) / 1000.0
    if salary_k <= 0:
        return None
    return (float(our_projection) - float(market_implied)) / salary_k


def leverage(our_projection: float, market_implied: float, salary: float,
             ownership: float) -> float | None:
    score = edge_score(our_projection, market_implied, salary)
    if score is None:
        return None
    own = min(1.0, max(0.0, float(ownership)))
    return score * (1.0 - own)


def leveraged_points(our_projection: float, market_implied: float, salary: float,
                     ownership: float, lam: float) -> float | None:
    lev = leverage(our_projection, market_implied, salary, ownership)
    if lev is None:
        return None
    return float(our_projection) + float(lam) * lev
