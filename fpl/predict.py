"""Match predictions: score, win/draw/loss probabilities, goals markets - XPERT's model next to the betting market,
with a track record that learns from every result.

* Model: each fixture's expected goals (the same numbers behind fixture difficulty and player projections) go into
  a Poisson score grid with a Dixon-Coles low-score correction.
* Market: DraftKings 1X2 and over/under 2.5 lines via ESPN's free match summaries, converted to probabilities with
  the bookmaker's margin removed.
* XPERT's published probabilities blend the two. How much to lean on the market, a goal-scale correction and the
  draw correction are learned from settled matches (log-loss, shrunk towards sensible defaults until there's evidence).
* Every prediction is saved before kickoff (DATA_DIR/track/matches) and scored after full time.
"""
import json
import math
import os
import time
from datetime import datetime, timedelta, timezone

from . import data
from .espn import BASE
from .names import match_team

TRACK = os.path.join(os.environ.get("DATA_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "track", "matches")
DEFAULTS = {"scale": 1.0, "rho": -0.05, "w": 0.3}
SPREAD = {"rho": 0.05, "w": 0.2}   # how far evidence must push a parameter before it moves much
MAX_GOALS = 8
ODDS_GWS = 2   # bookmakers only price the next couple of rounds
SCALE_PRIOR_GOALS = 60   # ~2 gameweeks of goals before the goal scale moves much


# ------------------------------------------------------------------ maths
def _pois(k, lam):
    return math.exp(-lam) * lam ** k / math.factorial(k)


def grid(lh, la, rho):
    g = [[_pois(i, lh) * _pois(j, la) for j in range(MAX_GOALS + 1)] for i in range(MAX_GOALS + 1)]
    # Dixon-Coles: low scores (0-0, 1-1 vs 1-0, 0-1) are correlated in real football
    g[0][0] *= max(0.0, 1 - lh * la * rho)
    g[0][1] *= max(0.0, 1 + lh * rho)
    g[1][0] *= max(0.0, 1 + la * rho)
    g[1][1] *= max(0.0, 1 - rho)
    tot = sum(map(sum, g))
    return [[x / tot for x in row] for row in g]


def outcome_probs(g):
    h = sum(g[i][j] for i in range(len(g)) for j in range(len(g)) if i > j)
    d = sum(g[i][i] for i in range(len(g)))
    return {"h": h, "d": d, "a": 1 - h - d}


def _american(ml):
    ml = float(ml)
    return 100 / (ml + 100) if ml > 0 else -ml / (-ml + 100)


def _blend(model, market, w):
    if not market:
        return dict(model)
    return {k: (1 - w) * model[k] + w * market[k] for k in ("h", "d", "a")}


def _logloss(p, res):
    return -math.log(max(p[res], 1e-6))


# ------------------------------------------------------------------ market odds (ESPN / DraftKings)
def market_odds(boot, kickoffs):
    """{(home_fpl_id, away_fpl_id): {"h","d","a","over25","provider"}} for upcoming PL matches in the given kickoff window."""
    if not kickoffs:
        return {}
    try:
        teams = data._get(f"{BASE}/eng.1/teams", "espn/pl_teams", 24 * data.HOUR)
        espn_teams = {t["team"]["id"]: [t["team"]["displayName"], t["team"].get("shortDisplayName", ""),
                                        t["team"].get("abbreviation", "")]
                      for t in teams["sports"][0]["leagues"][0]["teams"]}
    except Exception:
        return {}
    to_fpl = {}
    for t in boot["teams"]:
        eid = match_team(t, espn_teams)
        if eid:
            to_fpl[eid] = t["id"]
    lo, hi = min(kickoffs) - timedelta(days=1), max(kickoffs) + timedelta(days=1)
    months = sorted({lo.strftime("%Y%m"), hi.strftime("%Y%m")})
    out = {}
    for ym in months:
        try:
            sb = data._get(f"{BASE}/eng.1/scoreboard?dates={ym}", f"espn/pl_{ym}", 3 * data.HOUR)
        except Exception:
            continue
        for ev in sb.get("events", []):
            try:
                when = datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
            except Exception:
                continue
            if not (lo <= when <= hi):
                continue
            comp = ev["competitions"][0]
            sides = {c["homeAway"]: to_fpl.get(c["team"]["id"]) for c in comp["competitors"]}
            if not sides.get("home") or not sides.get("away"):
                continue
            try:
                s = data._get(f"{BASE}/eng.1/summary?event={ev['id']}", f"espn/sum_{ev['id']}", 3 * data.HOUR)
            except Exception:
                continue
            pc = (s.get("pickcenter") or s.get("odds") or [None])[0]
            if not pc:
                continue
            try:
                raw = {"h": _american(pc["homeTeamOdds"]["moneyLine"]), "d": _american(pc["drawOdds"]["moneyLine"]),
                       "a": _american(pc["awayTeamOdds"]["moneyLine"])}
            except Exception:
                continue
            tot = sum(raw.values())
            o = {k: v / tot for k, v in raw.items()}
            if pc.get("overUnder") == 2.5 and pc.get("overOdds") and pc.get("underOdds"):
                ov, un = _american(pc["overOdds"]), _american(pc["underOdds"])
                o["over25"] = ov / (ov + un)
            o["provider"] = (pc.get("provider") or {}).get("name")
            out[(sides["home"], sides["away"])] = o
    return out


# ------------------------------------------------------------------ track record + learning
def _dir():
    os.makedirs(TRACK, exist_ok=True)
    return TRACK


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _write(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def settled():
    """Every scored match: raw inputs saved before kickoff + the result."""
    rows = []
    for fn in sorted(os.listdir(_dir())):
        if fn.endswith("_eval.json"):
            rows += (_read(os.path.join(TRACK, fn)) or {}).get("matches", [])
    return rows


def _loss(rows, p):
    tot = 0.0
    for r in rows:
        g = grid(r["lh"] * p["scale"], r["la"] * p["scale"], p["rho"])
        tot += _logloss(_blend(outcome_probs(g), r.get("market"), p["w"]), r["result"])
    # prior: each parameter costs (distance / spread)^2 / 2, so a handful of matches can't swing it
    tot += sum(((p[k] - DEFAULTS[k]) / SPREAD[k]) ** 2 / 2 for k in ("rho", "w"))
    return tot


def calibration():
    """Learn scale, draw correction and market weight from settled matches (coarse grid search on log-loss)."""
    rows = settled()
    if not rows:
        return {**DEFAULTS, "n": 0}
    # goal scale: goals actually scored vs expected, with SCALE_PRIOR_GOALS of "the model is right" mixed in
    goals = sum(sum(int(x) for x in r["actual"].split("-")) for r in rows)
    lam = sum(r["lh"] + r["la"] for r in rows)
    s = max(0.8, min(1.2, (goals + SCALE_PRIOR_GOALS) / (lam + SCALE_PRIOR_GOALS)))
    # draw correction and market weight: best result log-loss (with the prior penalty)
    best, best_p = None, dict(DEFAULTS, scale=s)
    for rho in [-0.15 + 0.025 * i for i in range(9)]:
        for w in [0.1 * i for i in range(11)]:
            p = {"scale": s, "rho": rho, "w": w}
            v = _loss(rows, p)
            if best is None or v < best:
                best, best_p = v, p
    return {**{k: round(v, 3) for k, v in best_p.items()}, "n": len(rows), "goals": goals, "expected_goals": round(lam, 1)}


def snapshot(matches):
    """Save predictions for matches that haven't kicked off (overwritten until kickoff, then frozen)."""
    now = time.time()
    by_gw = {}
    for m in matches:
        by_gw.setdefault(m["gw"], []).append(m)
    for gw, ms in by_gw.items():
        path = os.path.join(_dir(), f"gw{gw}_pred.json")
        cur = _read(path) or {"gw": gw, "matches": {}}
        for m in ms:
            if m["kickoff_ts"] and m["kickoff_ts"] > now:
                cur["matches"][str(m["id"])] = {k: m[k] for k in ("id", "home", "away", "kickoff_ts", "lh_raw", "la_raw",
                                                                   "xpert", "model", "market", "score", "params")}
                cur["matches"][str(m["id"])]["saved"] = now
        _write(path, cur)


def evaluate(fixtures):
    """Score finished matches against what was saved before kickoff. Returns the GWs newly evaluated."""
    done = []
    fin = {f["id"]: f for f in fixtures if f.get("finished") and f.get("team_h_score") is not None}
    for fn in os.listdir(_dir()):
        if not fn.endswith("_pred.json"):
            continue
        gw = int(fn[2:].split("_")[0])
        epath = os.path.join(TRACK, f"gw{gw}_eval.json")
        pred = _read(os.path.join(TRACK, fn)) or {}
        ev = _read(epath) or {"gw": gw, "matches": []}
        have = {r["id"] for r in ev["matches"]}
        added = 0
        for mid, p in (pred.get("matches") or {}).items():
            f = fin.get(int(mid))
            if not f or int(mid) in have:
                continue
            hs, as_ = f["team_h_score"], f["team_a_score"]
            res = "h" if hs > as_ else "a" if as_ > hs else "d"
            ev["matches"].append({"id": int(mid), "home": p["home"], "away": p["away"], "lh": p["lh_raw"], "la": p["la_raw"],
                                  "market": p.get("market") and {k: p["market"][k] for k in ("h", "d", "a")},
                                  "xpert": p["xpert"], "model": p["model"], "score": p["score"],
                                  "actual": f"{hs}-{as_}", "result": res})
            added += 1
        if added:
            _write(epath, ev)
            done.append(gw)
    return done


def record():
    """Track record of XPERT vs the model alone vs the market, overall and per gameweek."""
    rows = settled()

    def stats(rs):
        if not rs:
            return None
        def acc(key):
            sub = [r for r in rs if r.get(key)]
            if not sub:
                return None
            hit = sum(1 for r in sub if max(r[key], key=r[key].get) == r["result"])
            return {"n": len(sub), "accuracy": round(hit / len(sub), 3),
                    "logloss": round(sum(_logloss(r[key], r["result"]) for r in sub) / len(sub), 3),
                    "brier": round(sum(sum((r[key][k] - (1 if k == r["result"] else 0)) ** 2 for k in "hda") for r in sub) / len(sub), 3)}
        return {"matches": len(rs), "xpert": acc("xpert"), "model": acc("model"), "market": acc("market"),
                "exact_scores": sum(1 for r in rs if r["score"] == r["actual"])}

    per = []
    for fn in sorted(os.listdir(_dir()), key=lambda x: (len(x), x)):
        if fn.endswith("_eval.json"):
            e = _read(os.path.join(TRACK, fn)) or {}
            s = stats(e.get("matches", []))
            if s:
                per.append({"gw": e["gw"], **s})
    recent = []
    for fn in sorted([f for f in os.listdir(_dir()) if f.endswith("_eval.json")], key=lambda x: -int(x[2:].split("_")[0]))[:2]:
        recent += (_read(os.path.join(TRACK, fn)) or {}).get("matches", [])
    return {"overall": stats(rows), "by_gw": sorted(per, key=lambda x: x["gw"]), "recent": recent[:20],
            "calibration": calibration(), "defaults": DEFAULTS}


# ------------------------------------------------------------------ predictions for the coming gameweeks
def build(model, boot=None):
    boot = boot or data.bootstrap()
    cal = calibration()
    p = {k: cal[k] for k in DEFAULTS}
    teams = model["teams"]
    fixtures = [f for f in data.fixtures() if f["event"] in model["gws"] and not f.get("finished")]
    kick = lambda f: datetime.fromisoformat(f["kickoff_time"].replace("Z", "+00:00")) if f.get("kickoff_time") else None
    odds_gws = set(model["gws"][:ODDS_GWS])
    try:
        odds = market_odds(boot, [kick(f) for f in fixtures if f["event"] in odds_gws and kick(f)])
    except Exception:
        odds = {}
    out = []
    for f in fixtures:
        h, a, gw = f["team_h"], f["team_a"], f["event"]
        mf = next((x for x in model["fixtures"].get(h, {}).get(gw, []) if x["opp"] == a and x["home"]), None)
        if not mf:
            continue
        lh, la = mf["gf"], mf["ga"]
        g = grid(lh * p["scale"], la * p["scale"], p["rho"])
        mp = outcome_probs(g)
        mk = odds.get((h, a))
        xp = _blend(mp, mk, p["w"])
        cells = sorted([(g[i][j], i, j) for i in range(MAX_GOALS + 1) for j in range(MAX_GOALS + 1)], reverse=True)
        # headline score: the likeliest scoreline within the likeliest result, so it agrees with the probabilities
        fav = max(xp, key=xp.get)
        side = lambda i, j: "h" if i > j else "a" if j > i else "d"
        pick = next(c for c in cells if side(c[1], c[2]) == fav)
        top = [pick] + [c for c in cells if c != pick][:2]
        over = 1 - sum(g[i][j] for i in range(3) for j in range(3) if i + j <= 2)
        btts = 1 - sum(g[0][j] for j in range(MAX_GOALS + 1)) - sum(g[i][0] for i in range(1, MAX_GOALS + 1))
        k = kick(f)
        out.append({
            "id": f["id"], "gw": gw, "home": teams[h]["short"], "away": teams[a]["short"],
            "home_name": teams[h]["name"], "away_name": teams[a]["name"],
            "kickoff": k.isoformat() if k else None, "kickoff_ts": k.timestamp() if k else None,
            "lh_raw": round(lh, 3), "la_raw": round(la, 3),
            "xg_home": round(lh * p["scale"], 2), "xg_away": round(la * p["scale"], 2),
            "score": f"{top[0][1]}-{top[0][2]}", "top_scores": [{"score": f"{i}-{j}", "p": round(pr, 3)} for pr, i, j in top],
            "model": {k_: round(v, 4) for k_, v in mp.items()},
            "market": {k_: (round(v, 4) if isinstance(v, float) else v) for k_, v in mk.items()} if mk else None,
            "xpert": {k_: round(v, 4) for k_, v in xp.items()},
            "over25": round(over, 3), "btts": round(btts, 3), "params": p,
        })
    out.sort(key=lambda m: (m["gw"], m["kickoff_ts"] or 0))
    try:
        snapshot(out)
    except Exception as e:
        print("[predict] snapshot failed:", e, flush=True)
    return {"matches": out, "gws": model["gws"], "calibration": cal, "odds_found": len(odds),
            "odds_gws": sorted(odds_gws)}
