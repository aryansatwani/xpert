"""International football model.

Core (the SJC Consultancy approach): a Poisson regression of goals, log(goals) = base + attack(team) - defence(opponent)
+ home advantage, fitted on recent internationals with each match weighted by how much the tournament matters
(World Cup most, friendlies least - the SJC priority list). Additions:
  * recency: older matches count less (half-life HALF_LIFE days), and L2 shrinkage pulls teams with few games
    towards average, so one lucky result can't make a minnow look elite;
  * squad quality: market value of each nation's current squad (FotMob);
  * player form: minutes-weighted recent match ratings of the squad's regular players, club and country (FotMob).
    Squad and form enter as two learned adjustments on top of the results model;
  * a Dixon-Coles draw correction (plain Poisson under-predicts draws).
Everything is checked out of sample: the results model is fitted before HOLDOUT_FROM, the squad/form/draw
adjustments are learned on HOLDOUT_FROM..TEST_FROM, and all variants are scored on matches from TEST_FROM on.
"""
import math
import time
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from scipy import sparse

from . import data, geo

PROX_SCALE = 3000   # km at which the "near the venue" boost falls to about a third (tuned: see tune_proximity)

HALF_LIFE = 3 * 365
LOOKBACK_YEARS = 6
MAX_GOALS = 10
# SJC Consultancy's tournament priority (1 = most important) -> weight
PRIORITY = {
    "FIFA World Cup": 1, "UEFA Euro": 2, "Copa América": 2, "African Cup of Nations": 2, "AFC Asian Cup": 2,
    "Gold Cup": 2, "Oceania Nations Cup": 2, "CAFA Nations Cup": 3, "EAFF Championship": 3, "WAFF Championship": 3,
    "COSAFA Cup": 3, "SAFF Cup": 3, "AFF Championship": 3, "ASEAN Championship": 3, "West African Cup": 3, "CECAFA Cup": 3,
    "Gulf Cup": 3, "Arab Cup": 3, "CFU Caribbean Cup": 3, "FIFA World Cup qualification": 4,
    "CONCACAF Nations League": 4, "UEFA Nations League": 4, "Africa Cup of Nations qualification": 5,
    "African Cup of Nations qualification": 5, "Gold Cup qualification": 5, "UEFA Euro qualification": 5,
    "AFC Asian Cup qualification": 5, "Oceania Nations Cup qualification": 5,
}
WEIGHT = {1: 1.0, 2: 0.9, 3: 0.75, 4: 0.85, 5: 0.75, 6: 0.6, 7: 0.6, 8: 0.45}


def tournament_weight(t):
    if t in PRIORITY:
        return WEIGHT[PRIORITY[t]]
    if "Friendly" in t:
        return WEIGHT[8]
    if "qualification" in t:
        return WEIGHT[6]
    return WEIGHT[7]


# ------------------------------------------------------------------ results model (SJC Poisson + recency + shrinkage)
_prox_cache = {}


def _prox(team, venue, scale):
    k = (team, venue, scale)
    if k not in _prox_cache:
        _prox_cache[k] = geo.proximity(team, venue, scale)
    return _prox_cache[k]


CONFED_EVENTS = {"UEFA": ("UEFA Euro", "UEFA Nations League"), "AFC": ("AFC Asian Cup",), "CAF": ("African Cup of Nations", "Africa Cup of Nations"),
                 "CONCACAF": ("Gold Cup", "CONCACAF Nations League", "CFU Caribbean Cup"), "CONMEBOL": ("Copa América",),
                 "OFC": ("Oceania Nations Cup",)}
_confed = {}


def confederations(res):
    """Each team's confederation, from the continental competitions it has played in (most often wins)."""
    key = len(res)
    if key in _confed:
        return _confed[key]
    from collections import Counter, defaultdict
    cnt = defaultdict(Counter)
    for r in res[["home_team", "away_team", "tournament"]].itertuples(index=False):
        for c, evs in CONFED_EVENTS.items():
            if any(r.tournament.startswith(e) for e in evs):
                cnt[r.home_team][c] += 1
                cnt[r.away_team][c] += 1
                break
    out = {t: c.most_common(1)[0][0] for t, c in cnt.items()}
    for t in ("Argentina", "Brazil", "Uruguay", "Chile", "Colombia", "Peru", "Ecuador", "Paraguay", "Bolivia", "Venezuela"):
        out[t] = "CONMEBOL"
    _confed[key] = out
    return out


GOAL_CAP = None      # cap goals per side when fitting (blowouts against minnows), None = off
XCONF_WEIGHT = 3.0   # extra weight on matches between confederations (the only evidence of their relative strength)


def fit_results(res, asof, alpha=0.002, prox_scale=None):
    """Weighted Poisson GLM on matches before `asof`. Returns {teams, att, dfn, base, home, near, n_eff}.
    `near`: learned boost for playing close to the venue country (neighbours at a tournament feel like home)."""
    prox_scale = prox_scale or PROX_SCALE
    from sklearn.linear_model import PoissonRegressor
    asof = pd.Timestamp(asof)
    m = res[(res.date < asof) & (res.date >= asof - pd.DateOffset(years=LOOKBACK_YEARS))].copy()
    age = (asof - m.date).dt.days.values
    w = m.tournament.map(tournament_weight).values * 0.5 ** (age / HALF_LIFE)
    if XCONF_WEIGHT != 1.0:
        cf = confederations(res)
        cross = np.array([cf.get(h) and cf.get(a_) and cf.get(h) != cf.get(a_) for h, a_ in zip(m.home_team.values, m.away_team.values)])
        w = w * np.where(cross, XCONF_WEIGHT, 1.0)
    teams = sorted(set(m.home_team) | set(m.away_team))
    idx = {t: i for i, t in enumerate(teams)}
    n, T = len(m), len(teams)
    hi = m.home_team.map(idx).values
    ai = m.away_team.map(idx).values
    home_flag = (~m.neutral.astype(bool)).astype(float).values
    rows = np.arange(2 * n)
    team_col = np.concatenate([hi, ai])
    opp_col = np.concatenate([ai, hi]) + T
    X = sparse.csr_matrix((np.ones(4 * n), (np.concatenate([rows, rows]), np.concatenate([team_col, opp_col]))), shape=(2 * n, 2 * T))
    # nearness to the venue for each side (the real home side is covered by the home flag instead)
    venue = m.country.values
    # only at neutral venues (tournaments): in a normal home game the home flag already says who's at home
    nh = np.array([0.0 if hf else _prox(t, v, prox_scale) for t, v, hf in zip(m.home_team.values, venue, home_flag)])
    na = np.array([0.0 if hf else (_prox(t, v, prox_scale) if t != v else 1.0) for t, v, hf in zip(m.away_team.values, venue, home_flag)])
    near = np.concatenate([nh - na, na - nh])
    X = sparse.hstack([X, sparse.csr_matrix(np.concatenate([home_flag, np.zeros(n)]).reshape(-1, 1)),
                       sparse.csr_matrix(near.reshape(-1, 1))]).tocsr()
    y = np.concatenate([m.home_score.values, m.away_score.values])
    if GOAL_CAP:
        y = np.minimum(y, GOAL_CAP)
    sw = np.concatenate([w, w])
    glm = PoissonRegressor(alpha=alpha, max_iter=1000, tol=1e-6).fit(X, y, sample_weight=sw)
    c = glm.coef_
    n_eff = np.bincount(np.concatenate([hi, ai]), weights=np.concatenate([w, w]), minlength=T)
    return {"teams": teams, "idx": idx, "att": c[:T], "dfn": -c[T:2 * T], "home": float(c[2 * T]), "near": float(c[2 * T + 1]),
            "prox_scale": prox_scale, "base": float(glm.intercept_), "n_eff": n_eff, "asof": str(asof.date())}


def lambdas(R, home, away, neutral=True, adj=None, venue=None):
    """Expected goals for each side. Unknown teams count as average (0). `venue`: country the match is played in
    (neutral games); for a home game the venue is the home side's country."""
    i, j = R["idx"].get(home), R["idx"].get(away)
    ah, dh = (R["att"][i], R["dfn"][i]) if i is not None else (0.0, 0.0)
    aa, da = (R["att"][j], R["dfn"][j]) if j is not None else (0.0, 0.0)
    lh = R["base"] + ah - da + (0 if neutral else R["home"])
    la = R["base"] + aa - dh
    v = venue if neutral else None
    if v and R.get("near"):
        sc = R.get("prox_scale", PROX_SCALE)
        nh = 0.0 if not neutral else _prox(home, v, sc)
        na = _prox(away, v, sc) if away != v else 1.0
        lh += R["near"] * (nh - na)
        la += R["near"] * (na - nh)
    if adj:
        d = adj(home, away)
        lh += d
        la -= d
    return math.exp(lh), math.exp(la)


def score_grid(lh, la, rho=0.0):
    k = np.arange(MAX_GOALS + 1)
    from scipy.stats import poisson
    g = np.outer(poisson.pmf(k, lh), poisson.pmf(k, la))
    if rho:
        g[0, 0] *= max(0.0, 1 - lh * la * rho)
        g[0, 1] *= max(0.0, 1 + lh * rho)
        g[1, 0] *= max(0.0, 1 + la * rho)
        g[1, 1] *= max(0.0, 1 - rho)
    return g / g.sum()


def outcome(g):
    return float(np.tril(g, -1).sum()), float(np.trace(g)), float(np.triu(g, 1).sum())


# ------------------------------------------------------------------ squad quality + player form
FORM_WINDOW = 365
FORM_MIN_MINUTES = 20
FORM_TOP = 14


def squad_features(squads, asof=None):
    """{team: {"value": log10 total value of the 23 most valuable, "form": minutes-weighted rating of the
    regulars (only matches before `asof`), "players": [...]} }"""
    asof = pd.Timestamp(asof or datetime.utcnow())
    lo = asof - timedelta(days=FORM_WINDOW)
    out = {}
    for team, s in squads.items():
        if not s or not s.get("players"):
            continue
        ps = s["players"]
        vals = sorted((p.get("value") or 0 for p in ps), reverse=True)[:23]
        rows = []
        for p in ps:
            ms = [m for m in p.get("matches", []) if m["rating"] and m["minutes"] >= FORM_MIN_MINUTES
                  and m["date"] and lo <= pd.Timestamp(m["date"]) < asof]
            mins = sum(m["minutes"] for m in ms)
            if mins:
                r = sum(m["rating"] * m["minutes"] for m in ms) / mins
                rows.append({"id": p["id"], "name": p["name"], "club": p.get("club"), "position": p.get("position"),
                             "value": p.get("value") or 0, "rating": round(r, 2), "minutes": mins, "matches": len(ms),
                             "goals": sum(m["goals"] for m in ms), "assists": sum(m["assists"] for m in ms),
                             "last5": [m["rating"] for m in sorted(ms, key=lambda m: m["date"], reverse=True)[:5]]})
        regs = sorted(rows, key=lambda r: -r["minutes"])[:FORM_TOP]
        tm = sum(r["minutes"] for r in regs)
        out[team] = {"value": math.log10(sum(vals) + 1) if sum(vals) else None,
                     "form": sum(r["rating"] * r["minutes"] for r in regs) / tm if tm else None,
                     "total_value": sum(vals), "players": sorted(rows, key=lambda r: -r["rating"] * min(1, r["minutes"] / 900))}
    return out


def _z(feats):
    """Standardise value and form across teams; missing -> 0 (average)."""
    out = {}
    for k in ("value", "form"):
        xs = [f[k] for f in feats.values() if f.get(k) is not None]
        mu, sd = (float(np.mean(xs)), float(np.std(xs)) or 1.0) if xs else (0.0, 1.0)
        out[k] = {t: ((f[k] - mu) / sd if f.get(k) is not None else 0.0) for t, f in feats.items()}
        out[k + "_stats"] = (mu, sd)
    return out


def make_adj(Z, b_value, b_form):
    def adj(home, away):
        dv = Z["value"].get(home, 0.0) - Z["value"].get(away, 0.0)
        df = Z["form"].get(home, 0.0) - Z["form"].get(away, 0.0)
        return 0.5 * (b_value * dv + b_form * df)
    return adj


# ------------------------------------------------------------------ evaluation helpers
def _ll(m, R, adj=None, rho=0.0):
    """Mean 1X2 log-loss, accuracy, Brier and goals log-likelihood over matches m."""
    from scipy.stats import poisson
    ll = br = gl = 0.0
    hit = 0
    for r in m.itertuples(index=False):
        lh, la = lambdas(R, r.home_team, r.away_team, bool(r.neutral), adj, r.country)
        g = score_grid(lh, la, rho)
        p = outcome(g)
        res = 0 if r.home_score > r.away_score else 1 if r.home_score == r.away_score else 2
        ll += -math.log(max(p[res], 1e-9))
        br += sum((p[k] - (1 if k == res else 0)) ** 2 for k in range(3))
        hit += int(int(np.argmax(p)) == res)
        gl += -(poisson.logpmf(r.home_score, lh) + poisson.logpmf(r.away_score, la))
    n = max(len(m), 1)
    return {"n": len(m), "logloss": round(ll / n, 4), "brier": round(br / n, 4), "accuracy": round(hit / n, 4),
            "goals_nll": round(gl / n, 4)}


def _fit_adj(m, R, Z):
    """Learn squad-value / form weights and the draw correction on matches m (coarse grid, log-loss)."""
    best = None
    for bv in (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8):
        for bf in (0.0, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4):
            adj = make_adj(Z, bv, bf)
            s = _ll(m, R, adj, 0.0)["logloss"]
            if best is None or s < best[0]:
                best = (s, bv, bf)
    _, bv, bf = best
    adj = make_adj(Z, bv, bf)
    rho = min((-0.15, -0.1, -0.05, 0.0, 0.05), key=lambda r_: _ll(m, R, adj, r_)["logloss"])
    return bv, bf, rho


def backtest(res, squads_now, holdout_from="2026-06-01", test_from="2026-09-01"):
    """Fit before holdout_from; learn adjustments on holdout_from..test_from; score everything on test_from on."""
    R = fit_results(res, holdout_from)
    feats = squad_features(squads_now, asof=holdout_from)       # form only from matches before the holdout
    Z = _z(feats)
    hold = res[(res.date >= holdout_from) & (res.date < test_from)]
    test = res[res.date >= test_from]
    bv, bf, rho = _fit_adj(hold, R, Z)
    # the results model refitted up to test_from for the test (as it would be in use)
    R2 = fit_results(res, test_from)
    variants = {
        "results only (SJC Poisson)": _ll(test, R2),
        "+ draw correction": _ll(test, R2, None, rho),
        "+ squad value": _ll(test, R2, make_adj(Z, bv, 0.0), rho),
        "+ squad value + player form": _ll(test, R2, make_adj(Z, bv, bf), rho),
    }
    covered = sum(1 for r in test.itertuples() if r.home_team in feats and r.away_team in feats)
    return {"params": {"value": bv, "form": bf, "rho": rho}, "variants": variants, "test_matches": int(len(test)),
            "test_with_squads": covered, "holdout_matches": int(len(hold)),
            "holdout_from": holdout_from, "test_from": test_from}


def tune_alpha(res, cut="2025-06-01", end="2026-06-01"):
    """Shrinkage strength for the results model, by out-of-sample log-loss."""
    test = res[(res.date >= cut) & (res.date < end)]
    out = {}
    for a in (0.0001, 0.0002, 0.0005, 0.001, 0.002):
        out[a] = _ll(test, fit_results(res, cut, alpha=a))["logloss"]
    return min(out, key=out.get), out


def tune_proximity(res, cut="2025-06-01", end="2026-06-01", alpha=0.0005):
    """How far the near-the-venue boost reaches, by out-of-sample log-loss (0 = no proximity term at all)."""
    test = res[(res.date >= cut) & (res.date < end)]
    out = {}
    for sc in (500, 1000, 1500, 2500, 4000):
        out[sc] = _ll(test, fit_results(res, cut, alpha=alpha, prox_scale=sc))["logloss"]
    R0 = fit_results(res, cut, alpha=alpha, prox_scale=1e-9)   # effectively off
    out["off"] = _ll(test, R0)["logloss"]
    return out
