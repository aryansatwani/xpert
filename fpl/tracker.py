"""Track record: save every projection/recommendation before a deadline, score it after the gameweek,
and learn a calibration correction from the results.

Files (under DATA_DIR/track/<comp>/):
  gw<N>_model.json         projections for every player, last saved before the deadline
  gw<N>_user_<hash>.json   that user's recommended XI, captain and transfers, last saved before the deadline
  gw<N>_eval.json          scoring once the gameweek is over
Calibration: per position, actual / projected points across all evaluated gameweeks, shrunk heavily towards
1.0 (needs a lot of evidence to move) and capped at +/-15%. Applied to future projections.
"""
import hashlib
import json
import math
import os
import time
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRACK_DIR = os.path.join(os.environ.get("DATA_DIR", ROOT), "track")
SHRINK_POINTS = 600   # pseudo-points of "the model is right" before a correction moves
MAX_ADJ = 0.15


def _dir(comp):
    d = os.path.join(TRACK_DIR, comp)
    os.makedirs(d, exist_ok=True)
    return d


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


def user_key(email):
    return hashlib.sha256(email.lower().encode()).hexdigest()[:12]


# ------------------------------------------------------------------ saving (before the deadline)
def snapshot_model(comp, gw, deadline_ts, players):
    """players: list of dicts with id, name, team_short, pos, price, xp (list; [0] = this gw), exp_mins, p_start."""
    if not gw or time.time() >= deadline_ts:
        return False
    _write(os.path.join(_dir(comp), f"gw{gw}_model.json"), {
        "gw": gw, "saved": time.time(), "deadline": deadline_ts,
        "players": {str(p["id"]): {"name": p["name"], "team": p["team_short"], "pos": p["pos"], "price": p["price"],
                                   "xp": round(p["xp"][0], 3) if p.get("xp") else 0, "exp_mins": p.get("exp_mins"),
                                   "p_start": p.get("p_start")} for p in players},
    })
    return True


def snapshot_user(comp, gw, deadline_ts, email, rec):
    """rec: {"squad": [...ids], "xi": [...], "captain": id, "transfers": [{"out", "in", "gain_next", "gain_horizon"}], "advice": str}"""
    if not gw or time.time() >= deadline_ts or not email:
        return False
    _write(os.path.join(_dir(comp), f"gw{gw}_user_{user_key(email)}.json"), {"gw": gw, "saved": time.time(), **rec})
    return True


# ------------------------------------------------------------------ scoring (after the gameweek)
def evaluate(comp, gw, actual):
    """actual: {player_id(str): {"points": int, "minutes": int}}. Writes gw<N>_eval.json."""
    d = _dir(comp)
    snap = _read(os.path.join(d, f"gw{gw}_model.json"))
    if not snap or not actual:
        return None
    rows = []
    for pid, s in snap["players"].items():
        a = actual.get(pid)
        if a is None:
            continue
        # judge players the model expected to play, or who did play
        if (s.get("exp_mins") or 0) < 30 and a["minutes"] == 0:
            continue
        rows.append((s["pos"], s["xp"], a["points"], a["minutes"], pid))
    if not rows:
        return None
    n = len(rows)
    err = [a - x for _, x, a, _, _ in rows]
    mae = sum(abs(e) for e in err) / n
    mx, ma = sum(r[1] for r in rows) / n, sum(r[2] for r in rows) / n
    cov = sum((r[1] - mx) * (r[2] - ma) for r in rows)
    vx, va = sum((r[1] - mx) ** 2 for r in rows), sum((r[2] - ma) ** 2 for r in rows)
    corr = cov / math.sqrt(vx * va) if vx and va else None
    by_pos = defaultdict(lambda: [0.0, 0.0, 0])
    for pos, x, a, _, _ in rows:
        by_pos[pos][0] += x; by_pos[pos][1] += a; by_pos[pos][2] += 1
    bins = defaultdict(lambda: [0.0, 0.0, 0])
    for _, x, a, _, _ in rows:
        b = min(int(x), 7)
        bins[b][0] += x; bins[b][1] += a; bins[b][2] += 1

    users = []
    for fn in os.listdir(d):
        if not (fn.startswith(f"gw{gw}_user_") and fn.endswith(".json")):
            continue
        u = _read(os.path.join(d, fn)) or {}
        pts = lambda i: (actual.get(str(i)) or {}).get("points", 0)
        xi = u.get("xi", [])
        cap = u.get("captain")
        best_cap = max(xi, key=pts) if xi else None
        tr = [{**t, "actual_gain": pts(t["in"]) - pts(t["out"]),
               "in_points": pts(t["in"]), "out_points": pts(t["out"])} for t in u.get("transfers", [])]
        users.append({"user": fn[len(f"gw{gw}_user_"):-5], "captain": cap, "captain_points": pts(cap) if cap else None,
                      "best_captain": best_cap, "best_captain_points": pts(best_cap) if best_cap else None,
                      "captain_hit": bool(cap and pts(cap) >= pts(best_cap)), "transfers": tr,
                      "xi_points": sum(pts(i) for i in xi), "xi_projected": u.get("xi_xp")})
    out = {
        "gw": gw, "evaluated": time.time(), "players": n,
        "mae": round(mae, 3), "bias": round(sum(err) / n, 3), "corr": round(corr, 3) if corr is not None else None,
        "projected_total": round(sum(r[1] for r in rows), 1), "actual_total": sum(r[2] for r in rows),
        "by_pos": {p: {"xp": round(v[0], 1), "actual": v[1], "n": v[2]} for p, v in by_pos.items()},
        "bins": {str(b): {"xp": round(v[0] / v[2], 2), "actual": round(v[1] / v[2], 2), "n": v[2]} for b, v in sorted(bins.items())},
        "top_misses": sorted([{"id": int(pid), "pos": pos, "xp": x, "actual": a} for pos, x, a, _, pid in rows],
                             key=lambda r: -abs(r["actual"] - r["xp"]))[:10],
        "users": users,
    }
    _write(os.path.join(d, f"gw{gw}_eval.json"), out)
    return out


def calibration(comp):
    """Per-position multiplier learned from every evaluated gameweek (1.0 = no change)."""
    d = _dir(comp)
    tot = defaultdict(lambda: [0.0, 0.0])
    for fn in os.listdir(d):
        if fn.endswith("_eval.json"):
            e = _read(os.path.join(d, fn)) or {}
            for pos, v in (e.get("by_pos") or {}).items():
                tot[pos][0] += v["xp"]; tot[pos][1] += v["actual"]
    out = {}
    for pos, (xp, act) in tot.items():
        f = (act + SHRINK_POINTS) / (xp + SHRINK_POINTS) if xp else 1.0
        out[pos] = round(max(1 - MAX_ADJ, min(1 + MAX_ADJ, f)), 3)
    return out


def summary(comp, email=None):
    d = _dir(comp)
    evals = sorted([e for e in (_read(os.path.join(d, f)) for f in os.listdir(d) if f.endswith("_eval.json")) if e],
                   key=lambda e: e["gw"])
    snaps = sorted(int(f[2:].split("_")[0]) for f in os.listdir(d) if f.endswith("_model.json"))
    me = user_key(email) if email else None
    mine = []
    for e in evals:
        u = next((x for x in e.get("users", []) if x["user"] == me), None)
        if u:
            mine.append({"gw": e["gw"], **u})
    pending = [g for g in snaps if g not in {e["gw"] for e in evals}]
    my_pending = []
    for g in pending:
        u = _read(os.path.join(d, f"gw{g}_user_{me}.json")) if me else None
        if u:
            my_pending.append(u)
    for e in evals:
        e.pop("users", None)
    return {"evaluated": evals, "snapshots": snaps, "pending": pending, "mine": mine, "my_pending": my_pending,
            "calibration": calibration(comp), "shrink_points": SHRINK_POINTS, "max_adj": MAX_ADJ}
