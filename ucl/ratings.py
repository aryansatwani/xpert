"""UCL team strength, shared by the projections and the match predictor, and tuned by cross-validation.

strength = draw pot (UEFA's coefficient ranking), blended with domestic form (scaled by league strength), then moved by
this season's UCL results. The blend's settings are re-tuned after every matchday: each finished matchday is predicted
from all the others (leave-one-matchday-out), and the settings with the best log-loss are kept, but only when they beat
the ones in use by a clear margin, so a single odd matchday can't swing them.
"""
import itertools
import json
import math
import os
import time

import numpy as np

from fpl.tracker import TRACK_DIR

POT_PRIOR = {"Pot 1": (1.25, 0.80), "Pot 2": (1.05, 0.95), "Pot 3": (0.92, 1.08), "Pot 4": (0.80, 1.22)}
# league strength, roughly following the UEFA country coefficient ranking (England = 1.0)
LEAGUE_FACTOR = {"ENG": 1.0, "ESP": 0.96, "ITA": 0.94, "GER": 0.93, "FRA": 0.86, "POR": 0.80, "NED": 0.78,
                 "BEL": 0.72, "TUR": 0.70, "CZE": 0.67, "AUT": 0.67, "SCO": 0.64, "GRE": 0.66, "SUI": 0.65,
                 "DEN": 0.64, "NOR": 0.63, "POL": 0.62, "CRO": 0.62, "UKR": 0.62, "SRB": 0.60, "ISR": 0.58,
                 "SWE": 0.58, "CYP": 0.57, "HUN": 0.56, "SVN": 0.52, "ROU": 0.55, "BUL": 0.52, "AZE": 0.52,
                 "KAZ": 0.50, "SVK": 0.52}
HOME, AWAY = 1.08, 0.92
MU_PRIOR = 1.5
# first tuned on 2026/27 matchdays 1-5 (90 matches): log-loss 0.82 vs 0.86 for pots alone and 0.90 for the old weights
DEFAULTS = {"pot_spread": 2.0, "dom_weight": 0.5, "dom_power": 0.5, "league_power": 2.0, "ucl_pseudo": 32, "rho": -0.05}
GRID = {"pot_spread": (1.0, 1.5, 2.0, 2.5), "dom_weight": (0.0, 0.25, 0.5, 0.75), "dom_power": (0.5, 0.7),
        "league_power": (1.0, 2.0, 3.0), "ucl_pseudo": (8, 16, 32, 64), "rho": (-0.1, -0.05, 0.0)}
MIN_GAIN = 0.005   # log-loss a new setting must win by before it replaces the current one
MAX_GOALS = 10


def _path():
    d = os.path.join(TRACK_DIR, "ucl")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "params.json")


def load():
    """{"params": ..., "history": [...]}: the settings in use and every past tuning."""
    try:
        with open(_path(), encoding="utf-8") as f:
            st = json.load(f)
        return {"params": {**DEFAULTS, **st.get("params", {})}, "history": st.get("history", [])}
    except (OSError, ValueError):
        return {"params": dict(DEFAULTS), "history": []}


def finished(fx_all):
    """[(matchday, home id, away id, home goals, away goals)] for every finished UCL match."""
    return [(int(m["mdId"]), mt["htId"], mt["atId"], int(mt.get("htScore") or 0), int(mt.get("atScore") or 0))
            for m in fx_all for mt in m["match"] if str(mt.get("matchStatus")) == "2"]


def team_ratings(teams, dom, games, P):
    """teams: UEFA team rows; dom: {team id: (gf/g, ga/g, league avg, country, games)}; games: finished matches to learn
    from. Returns ({team id: {"att", "def", "dom"}}, mu)."""
    gf, ga, n = {}, {}, {}
    for _, h, a, hs, as_ in games:
        for tid, f, g in ((h, hs, as_), (a, as_, hs)):
            gf[tid] = gf.get(tid, 0) + f; ga[tid] = ga.get(tid, 0) + g; n[tid] = n.get(tid, 0) + 1
    mu = (sum(gf.values()) + MU_PRIOR * 20) / (sum(n.values()) + 20)
    R = {}
    for t in teams:
        tid = t["id"]
        pa, pd_ = (x ** P["pot_spread"] for x in POT_PRIOR.get(t.get("htPtName"), (1.0, 1.0)))
        d = dom.get(tid)
        if d:
            f, g, avg, cc, k = d
            lf = LEAGUE_FACTOR.get(cc, 0.6) ** P["league_power"]
            w = P["dom_weight"] * min(k, 10) / 10
            pa = pa ** (1 - w) * (lf * (f / avg) ** P["dom_power"]) ** w
            pd_ = pd_ ** (1 - w) * ((1 / lf) * (g / avg) ** P["dom_power"]) ** w
        R[tid] = {"att": pa, "def": pd_, "dom": d}
    ma, md = (sum(r[k] for r in R.values()) / len(R) for k in ("att", "def"))
    for tid, r in R.items():
        r["att"] /= ma; r["def"] /= md
        if n.get(tid):
            k = P["ucl_pseudo"]
            r["att"] = (k * r["att"] + gf[tid] / mu) / (k + n[tid])
            r["def"] = (k * r["def"] + ga[tid] / mu) / (k + n[tid])
    return R, mu


def expected_goals(R, mu, h, a):
    return mu * R[h]["att"] * R[a]["def"] * HOME, mu * R[a]["att"] * R[h]["def"] * AWAY


_K = np.arange(MAX_GOALS + 1)
_LOGFACT = np.array([math.lgamma(k + 1) for k in _K])


def score_grid(lh, la, rho):
    """Poisson score probabilities with the Dixon-Coles low-score correction."""
    ph = np.exp(_K * math.log(lh) - lh - _LOGFACT)
    pa = np.exp(_K * math.log(la) - la - _LOGFACT)
    g = np.outer(ph, pa)
    g[0, 0] *= max(0.0, 1 - lh * la * rho); g[0, 1] *= max(0.0, 1 + lh * rho)
    g[1, 0] *= max(0.0, 1 + la * rho); g[1, 1] *= max(0.0, 1 - rho)
    return g / g.sum()


def outcome(g):
    return {"h": float(np.tril(g, -1).sum()), "d": float(np.trace(g)), "a": float(np.triu(g, 1).sum())}


def cross_validate(teams, dom, games, P):
    """Leave-one-matchday-out: mean 1X2 log-loss and goals log-loss over every finished match."""
    ll = gl = 0.0
    for md in sorted({g[0] for g in games}):
        R, mu = team_ratings(teams, dom, [g for g in games if g[0] != md], P)
        for _, h, a, hs, as_ in (g for g in games if g[0] == md):
            lh, la = expected_goals(R, mu, h, a)
            g = score_grid(lh, la, P["rho"])
            o = outcome(g)
            ll -= math.log(max(1e-9, o["h" if hs > as_ else "a" if as_ > hs else "d"]))
            gl -= math.log(max(1e-12, g[min(hs, MAX_GOALS), min(as_, MAX_GOALS)]))
    n = len(games) or 1
    return round(ll / n, 4), round(gl / n, 4)


def tune(teams, dom, games, force=False):
    """Re-tune when matches have finished since the last tuning. Returns the state saved."""
    st = load()
    last = st["history"][-1] if st["history"] else None
    mds = sorted({g[0] for g in games})
    if len(mds) < 3 or (not force and last and last["matches"] == len(games)):
        return st
    cur = cross_validate(teams, dom, games, st["params"])
    best, best_p = cur, st["params"]
    for combo in itertools.product(*GRID.values()):
        P = dict(zip(GRID, combo))
        v = cross_validate(teams, dom, games, P)
        if v[0] < best[0]:
            best, best_p = v, P
    keep = best[0] > cur[0] - MIN_GAIN
    chosen = st["params"] if keep else best_p
    pots = cross_validate(teams, {}, games, {**DEFAULTS, "pot_spread": 1.0, "dom_weight": 0.0, "ucl_pseudo": 10 ** 9})
    st["params"] = chosen
    st["history"].append({"t": time.time(), "matches": len(games), "matchdays": mds, "kept": keep,
                          "logloss": cur[0] if keep else best[0], "goals_ll": cur[1] if keep else best[1],
                          "best_found": best[0], "previous": cur[0], "pots_only": pots[0], "params": chosen})
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f)
    os.replace(tmp, _path())
    return st
