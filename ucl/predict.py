"""UCL match predictions with a track record that keeps itself honest.

* Each match's expected goals come from the same team strengths as the player projections (ucl/ratings.py), into a
  Poisson score grid with a Dixon-Coles low-score correction.
* Every prediction is saved before kickoff (DATA_DIR/track/ucl_matches) and scored at full time, next to a simple
  benchmark (draw pots only), so you can see whether the model earns its complexity.
* After each matchday the strength settings are re-tuned by leave-one-matchday-out cross-validation (ratings.tune).
"""
import json
import os
import time

from fpl.tracker import TRACK_DIR

from . import data, ratings

TRACK = os.path.join(TRACK_DIR, "ucl_matches")
POTS_ONLY = {**ratings.DEFAULTS, "pot_spread": 1.0, "dom_weight": 0.0, "ucl_pseudo": 10 ** 9}


def _dir():
    os.makedirs(TRACK, exist_ok=True)
    return TRACK


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def _probs(lh, la, rho):
    g = ratings.score_grid(lh, la, rho)
    o = ratings.outcome(g)
    n = g.shape[0]
    cells = sorted(((g[i, j], i, j) for i in range(n) for j in range(n)), reverse=True)
    side = lambda i, j: "h" if i > j else "a" if j > i else "d"
    fav = max(o, key=o.get)
    pick = next(c for c in cells if side(c[1], c[2]) == fav)  # headline score agrees with the likeliest result
    top = [pick] + [c for c in cells if c != pick][:2]
    return o, top, float(1 - g[:3, :3][[0, 0, 0, 1, 1, 2], [0, 1, 2, 0, 1, 0]].sum()), float(1 - g[0, :].sum() - g[1:, 0].sum())


def build(model):
    """Predictions for every upcoming match in the model's horizon (saved before kickoff)."""
    teams = {t["id"]: t for t in data.teams()}
    fx_all = data.fixtures()
    games = ratings.finished(fx_all)
    P = model["ratings"]["params"]
    R, mu = model["ratings"]["teams"], model["ratings"]["mu"]
    Rb, mub = ratings.team_ratings(list(teams.values()), {}, games, POTS_ONLY)
    out, now = [], time.time()
    for md in fx_all:
        if md["mdId"] not in model["gws"]:
            continue
        for mt in md["match"]:
            h, a = mt["htId"], mt["atId"]
            if str(mt.get("matchStatus")) == "2" or h not in R or a not in R:
                continue
            ko = data.parse_time(mt.get("dateTime"))
            lh, la = ratings.expected_goals(R, mu, h, a)
            o, top, over, btts = _probs(lh, la, P["rho"])
            ob, _, _, _ = _probs(*ratings.expected_goals(Rb, mub, h, a), POTS_ONLY["rho"])
            out.append({"id": str(mt.get("mId") or f"{md['mdId']}_{h}_{a}"), "gw": md["mdId"],
                        "home": teams[h]["countryCode"], "away": teams[a]["countryCode"],
                        "home_name": teams[h]["webName"], "away_name": teams[a]["webName"], "home_id": h, "away_id": a,
                        "kickoff": ko.isoformat() if ko else None, "kickoff_ts": ko.timestamp() if ko else None,
                        "xg_home": round(lh, 2), "xg_away": round(la, 2), "score": f"{top[0][1]}-{top[0][2]}",
                        "top_scores": [{"score": f"{i}-{j}", "p": round(float(p), 3)} for p, i, j in top],
                        "xpert": {k: round(v, 4) for k, v in o.items()}, "model": {k: round(v, 4) for k, v in o.items()},
                        "benchmark": {k: round(v, 4) for k, v in ob.items()}, "market": None,
                        "over25": round(over, 3), "btts": round(btts, 3)})
    out.sort(key=lambda m: (m["gw"], m["kickoff_ts"] or 0))
    for md in {m["gw"] for m in out}:  # save, frozen once a match kicks off
        path = os.path.join(_dir(), f"md{md}_pred.json")
        cur = _read(path) or {"md": md, "matches": {}}
        for m in out:
            if m["gw"] == md and m["kickoff_ts"] and m["kickoff_ts"] > now:
                cur["matches"][m["id"]] = {**{k: m[k] for k in ("id", "home", "away", "home_id", "away_id", "kickoff_ts",
                                                                 "xg_home", "xg_away", "score", "xpert", "benchmark")},
                                           "params": P, "saved": now}
        _write(path, cur)
    return {"matches": out, "gws": model["gws"], "calibration": None, "odds_found": 0, "odds_gws": [], "comp": "ucl"}


def evaluate():
    """Score saved predictions of finished matches. Returns the matchdays newly scored."""
    res = {}
    for md in data.fixtures():
        for mt in md["match"]:
            if str(mt.get("matchStatus")) == "2":
                res[(md["mdId"], mt["htId"], mt["atId"])] = (int(mt.get("htScore") or 0), int(mt.get("atScore") or 0))
    done = []
    for fn in os.listdir(_dir()):
        if not fn.endswith("_pred.json"):
            continue
        md = int(fn[2:].split("_")[0])
        pred = _read(os.path.join(TRACK, fn)) or {}
        epath = os.path.join(TRACK, f"md{md}_eval.json")
        ev = _read(epath) or {"md": md, "matches": []}
        have = {r["id"] for r in ev["matches"]}
        added = 0
        for mid, p in (pred.get("matches") or {}).items():
            r = res.get((md, p["home_id"], p["away_id"]))
            if not r or mid in have:
                continue
            ev["matches"].append({**{k: p[k] for k in ("id", "home", "away", "score", "xpert", "benchmark", "xg_home", "xg_away")},
                                  "actual": f"{r[0]}-{r[1]}", "result": "h" if r[0] > r[1] else "a" if r[1] > r[0] else "d"})
            added += 1
        if added:
            _write(epath, ev)
            done.append(md)
    return done


def record():
    """Live track record (predictions saved before kickoff) plus the cross-validation history of the strength settings."""
    import math

    def stats(rs):
        if not rs:
            return None

        def score(key):
            hit = sum(1 for r in rs if max(r[key], key=r[key].get) == r["result"])
            return {"n": len(rs), "accuracy": round(hit / len(rs), 3),
                    "logloss": round(-sum(math.log(max(1e-9, r[key][r["result"]])) for r in rs) / len(rs), 3),
                    "brier": round(sum(sum((r[key][k] - (k == r["result"])) ** 2 for k in "hda") for r in rs) / len(rs), 3)}
        return {"matches": len(rs), "xpert": score("xpert"), "benchmark": score("benchmark"),
                "exact_scores": sum(1 for r in rs if r["score"] == r["actual"])}

    evals = sorted((e for e in (_read(os.path.join(_dir(), f)) for f in os.listdir(_dir()) if f.endswith("_eval.json")) if e),
                   key=lambda e: e["md"])
    rows = [r for e in evals for r in e["matches"]]
    st = ratings.load()
    return {"overall": stats(rows), "by_gw": [{"gw": e["md"], **stats(e["matches"])} for e in evals if e["matches"]],
            "recent": [r for e in evals[-2:][::-1] for r in e["matches"]][:20],
            "tuning": st["history"][-8:], "params": st["params"], "defaults": ratings.DEFAULTS}
