"""F1 track record: how the projections did on races that have already happened.

Back-test: for every completed round R the model is rebuilt using only data from before R (no peeking) and its
projections and recommended team are scored against the official fantasy points.  Live snapshots of what we
recommended to each user before the deadline are scored the same way once the race is done.
"""
import json
import os
import time

import numpy as np

from fpl import auth

from . import data, model, team


def _dir():
    p = os.path.join(auth.DATA_DIR, "track", "f1")
    os.makedirs(p, exist_ok=True)
    return p


def _actual(gd):
    return {int(p["PlayerId"]): float(p.get("GamedayPoints") or 0) for p in data.players(gd)}


def _score_team(teamids, drs, act):
    return sum(act.get(i, 0) for i in teamids) + act.get(drs, 0)


BT_VERSION = 3


def backtest_round(rnd):
    """Raw projections for round `rnd` made with data from before it, plus the actual points (cached for good)."""
    p = os.path.join(_dir(), f"bt_{rnd}.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if d.get("v") == BT_VERSION:
            return d
    except (OSError, ValueError):
        pass
    old = model.N_SIMS
    model.N_SIMS = 1500
    try:
        m = model.build(cutoff=rnd)
    finally:
        model.N_SIMS = old
    act = _actual(rnd)
    rows = [{"id": q["id"], "code": q["code"], "kind": q["kind"], "xp": round(q["xp"][0], 2), "price": q["price"],
             "selected": q["selected"], "captained": q.get("captained") or 0, "actual": act.get(q["id"], 0.0)}
            for q in m["players"] if q["xp"] and q["id"] in act]
    race = next((r for r in m["races"] if r["round"] == rnd), {})
    out = {"v": BT_VERSION, "round": rnd, "name": race.get("name"), "iso": race.get("iso"),
           "budget": m["rules"]["budget"], "rows": rows}
    data._write(p, out)
    return out


def fit_calibration(rounds, prior_n=150):
    """actual ~ a + b*xp per kind, from finished rounds, shrunk toward no change (a=0, b=1)."""
    cal = {}
    for kind in ("driver", "constructor"):
        P = np.array([x["xp"] for b in rounds for x in b["rows"] if x["kind"] == kind])
        A = np.array([x["actual"] for b in rounds for x in b["rows"] if x["kind"] == kind])
        if len(P) < 30:
            cal[kind] = {"a": 0.0, "b": 1.0, "n": int(len(P))}
            continue
        b, a = np.polyfit(P, A, 1)
        w = len(P) / (len(P) + prior_n)
        bb = 1 + w * (b - 1)
        aa = w * a + (1 - w) * 0.0
        # keep the mean right after shrinking the slope
        aa = float(A.mean() - bb * P.mean()) * w
        cal[kind] = {"a": round(float(aa), 3), "b": round(float(min(1.6, max(0.7, bb))), 3), "n": int(len(P))}
    return cal


def apply_calibration(x, kind, cal):
    c = (cal or {}).get(kind) or {"a": 0.0, "b": 1.0}
    return c["a"] + c["b"] * x


def _pick(rows, budget, key):
    players = [{"id": r["id"], "kind": r["kind"], "price": r["price"], "xp": [key(r)]} for r in rows]
    res = team.optimise(players, 1, [], 0.0, 0, budget=budget)
    return res["plan"][0] if res else None


def _evaluate(b, cal):
    rows, act = b["rows"], {r["id"]: r["actual"] for r in b["rows"]}
    code = {r["id"]: r["code"] for r in rows}
    out = {k: b[k] for k in ("round", "name", "iso")}
    # the most-picked ("template") team at the time, as a yardstick; we get the same budget it costs
    # (real managers' team values grow during the season, so a fixed $100m would be an unfair handicap)
    tm = sorted([r for r in rows if r["kind"] == "driver"], key=lambda r: -r["selected"])[:5] + \
        sorted([r for r in rows if r["kind"] == "constructor"], key=lambda r: -r["selected"])[:2]
    budget = max(b["budget"], round(sum(r["price"] for r in tm), 1))
    out["budget"] = budget
    s = _pick(rows, budget, lambda r: apply_calibration(r["xp"], r["kind"], cal))
    if s:
        out["our_team"] = {"xp": round(sum(apply_calibration(next(r["xp"] for r in rows if r["id"] == i), next(r["kind"] for r in rows if r["id"] == i), cal) for i in s["team"])
                                     + apply_calibration(next(r["xp"] for r in rows if r["id"] == s["drs"]), "driver", cal), 1),
                           "actual": _score_team(s["team"], s["drs"], act), "codes": [code[i] for i in s["team"]],
                           "drs_code": code[s["drs"]], "cost": s["cost"]}
    h = _pick(rows, budget, lambda r: r["actual"])
    if h:
        out["perfect"] = {"actual": _score_team(h["team"], h["drs"], act), "codes": [code[i] for i in h["team"]], "drs_code": code[h["drs"]]}
    tdrs = max((r for r in tm if r["kind"] == "driver"), key=lambda r: r["captained"])
    out["template"] = {"actual": _score_team([r["id"] for r in tm], tdrs["id"], act), "codes": [r["code"] for r in tm],
                       "cost": round(sum(r["price"] for r in tm), 1)}
    return out


def snapshot_user(user, gameday, deadline, rec):
    """Store the user's recommended team for a race (overwritten until the deadline passes)."""
    p = os.path.join(_dir(), "users.json")
    try:
        with open(p, encoding="utf-8") as f:
            allr = json.load(f)
    except Exception:
        allr = {}
    allr.setdefault(user, {})[str(gameday)] = {**rec, "saved": time.time(), "deadline": deadline}
    data._write(p, allr)


def user_scores(user, last_round):
    """Points scored by the team XPERT recommended to this user, for each finished race."""
    try:
        with open(os.path.join(_dir(), "users.json"), encoding="utf-8") as f:
            mine = json.load(f).get(user, {})
    except (OSError, ValueError):
        return []
    return [{"gw": int(gd), "points": _score_team(r["team"], r["drs"], _actual(int(gd)))}
            for gd, r in sorted(mine.items(), key=lambda kv: int(kv[0])) if int(gd) <= last_round]


def summary(user, last_round):
    raw = []
    for r in range(2, last_round + 1):
        try:
            raw.append(backtest_round(r))
        except Exception as e:
            print(f"[f1 track] round {r} failed: {e}", flush=True)
    rounds = []
    for i, b in enumerate(raw):
        # calibration learned only from rounds that had finished before this one (no peeking)
        rounds.append(_evaluate(b, fit_calibration(raw[:i])))
    stats = {}
    for kind in ("driver", "constructor"):
        P = np.array([x["xp"] for b in raw for x in b["rows"] if x["kind"] == kind])
        A = np.array([x["actual"] for b in raw for x in b["rows"] if x["kind"] == kind])
        if len(P) > 5:
            stats[kind] = {"n": len(P), "corr": round(float(np.corrcoef(P, A)[0, 1]), 2), "mae": round(float(np.abs(P - A).mean()), 1),
                           "bias": round(float((P - A).mean()), 1)}
    try:
        with open(os.path.join(_dir(), "users.json"), encoding="utf-8") as f:
            mine = json.load(f).get(user, {})
    except Exception:
        mine = {}
    live = []
    for gd, rec in sorted(mine.items(), key=lambda kv: int(kv[0])):
        if int(gd) <= last_round:
            act = _actual(int(gd))
            live.append({"gameday": int(gd), "xp": rec.get("xp"), "actual": _score_team(rec["team"], rec["drs"], act),
                         "codes": rec.get("codes"), "transfers": rec.get("transfers")})
    return {"rounds": rounds, "stats": stats, "mine": live, "calibration": fit_calibration(raw)}


def live_calibration(last_round):
    """Calibration from every finished round, for the live projections (only rounds already back-tested on disk)."""
    raw = []
    for r in range(2, last_round + 1):
        p = os.path.join(_dir(), f"bt_{r}.json")
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("v") == BT_VERSION:
                raw.append(d)
        except (OSError, ValueError):
            pass
    return fit_calibration(raw)
