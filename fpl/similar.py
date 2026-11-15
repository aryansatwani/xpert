"""Player similarity: "who plays like X, for less?"

Each player becomes a style vector of per-90 underlying numbers (Understat + FPL): non-penalty xG, xA, shots,
key passes, xGChain, xGBuildup, defensive contributions and bonus (goalkeepers: saves, xG conceded, clean
sheets, bonus). Low-minute players are shrunk towards their position's average so a 90-minute cameo can't look
elite. Features are standardised across the comparison group, and similarity is a distance in that space.
"""
import math

OUTFIELD = [("npxg90", "Non-pen xG"), ("xa90", "xA"), ("shots90", "Shots"), ("kp90", "Key passes"),
            ("xgchain90", "xGChain"), ("xgbuildup90", "xGBuildup"), ("dc90", "Def. contributions"), ("bonus90", "Bonus")]
KEEPER = [("saves90", "Saves"), ("xgc90", "xG conceded"), ("cs90", "Clean sheets"), ("bonus90", "Bonus")]
# xG conceded is bad for a keeper: flip it so "higher = better" on every axis of the radar
INVERT = {"xgc90"}
STYLE_WORDS = {"npxg90": "box threat", "xa90": "chance creator", "shots90": "shot-happy", "kp90": "playmaker",
               "xgchain90": "involved in attacks", "xgbuildup90": "build-up hub", "dc90": "ball-winner",
               "bonus90": "bonus magnet", "saves90": "shot-stopper", "xgc90": "well protected", "cs90": "clean-sheet machine"}
PRIOR_MINS = 450   # minutes of "positional average" mixed into every player's rates
MIN_MINUTES = 180


def _raw(p):
    mins = p.get("minutes") or 0
    n90 = mins / 90 if mins else 0
    return {
        "npxg90": p["npxg90"] if p.get("npxg90") is not None else p.get("xg90"),
        "xa90": p.get("xa90"), "shots90": p.get("shots90"), "kp90": p.get("kp90"),
        "xgchain90": p.get("xgchain90"), "xgbuildup90": p.get("xgbuildup90"),
        "dc90": p.get("dc90"), "bonus90": p.get("bonus90"), "saves90": p.get("saves90"),
        "xgc90": (p.get("xgc") or 0) / n90 if n90 else None,
        "cs90": (p.get("cs") or 0) / n90 if n90 else None,
    }


def build(players):
    """Precompute every eligible player's shrunk feature vector. Returns {id: {...}} plus group stats."""
    feats = {}
    by_pos = {}
    for p in players:
        if (p.get("minutes") or 0) < MIN_MINUTES:
            continue
        feats[p["id"]] = _raw(p)
        by_pos.setdefault(p["pos"], []).append(p)

    # positional means for shrinkage (and for filling gaps where Understat has no match)
    means = {}
    for pos, ps in by_pos.items():
        keys = [k for k, _ in (KEEPER if pos == "GKP" else OUTFIELD)]
        means[pos] = {}
        for k in keys:
            vals = [feats[p["id"]][k] for p in ps if feats[p["id"]][k] is not None]
            means[pos][k] = sum(vals) / len(vals) if vals else 0.0

    vec = {}
    for p in players:
        if p["id"] not in feats:
            continue
        keys = [k for k, _ in (KEEPER if p["pos"] == "GKP" else OUTFIELD)]
        w = p["minutes"] / (p["minutes"] + PRIOR_MINS)
        mu = means[p["pos"]]
        vec[p["id"]] = {k: w * (feats[p["id"]][k] if feats[p["id"]][k] is not None else mu[k]) + (1 - w) * mu[k] for k in keys}
    return {"vec": vec, "means": means}


def _stats(ids, vec, keys):
    out = {}
    for k in keys:
        vals = [vec[i][k] for i in ids]
        m = sum(vals) / len(vals)
        sd = math.sqrt(sum((v - m) ** 2 for v in vals) / len(vals)) or 1.0
        out[k] = (m, sd, sorted(vals))
    return out


def _pct(sorted_vals, v):
    lo, hi = 0, len(sorted_vals)
    while lo < hi:
        mid = (lo + hi) // 2
        if sorted_vals[mid] < v:
            lo = mid + 1
        else:
            hi = mid
    return round(100 * lo / max(1, len(sorted_vals) - 1))


def similar(model, index, pid, same_pos=True, max_price=None, n=12):
    by_id = {p["id"]: p for p in model["players"]}
    target = by_id.get(pid)
    if not target:
        return {"error": "Unknown player."}
    vec = index["vec"]
    keeper = target["pos"] == "GKP"
    spec = KEEPER if keeper else OUTFIELD
    keys = [k for k, _ in spec]
    if pid not in vec:
        return {"error": f"{target['name']} hasn't played {MIN_MINUTES} minutes yet, so there's no style profile."}

    # the comparison group: same position, or every outfielder ("plays like" across roles)
    group = [i for i in vec if (by_id[i]["pos"] == target["pos"] if (same_pos or keeper) else by_id[i]["pos"] != "GKP")]
    st = _stats(group, vec, keys)
    z = lambda i: [(vec[i][k] - st[k][0]) / st[k][1] for k in keys]
    zt = z(pid)

    def profile(i):
        zi = z(i)
        return [{"key": k, "label": lab, "value": round(vec[i][k], 3),
                 "pct": (100 - _pct(st[k][2], vec[i][k])) if k in INVERT else _pct(st[k][2], vec[i][k]),
                 "z": round(zi[j], 2)} for j, (k, lab) in enumerate(spec)]

    def style(i):
        zi = dict(zip(keys, z(i)))
        zi = {k: (-v if k in INVERT else v) for k, v in zi.items()}
        top = [k for k, v in sorted(zi.items(), key=lambda x: -x[1]) if v > 0.6][:2]
        return [STYLE_WORDS[k] for k in top]

    rows = []
    for i in group:
        if i == pid:
            continue
        p = by_id[i]
        if p["status"] == "u":
            continue
        if max_price is not None and p["price"] > max_price:
            continue
        d = math.sqrt(sum((a - b) ** 2 for a, b in zip(z(i), zt)))
        sim = 100 * math.exp(-d * d / (2 * len(keys)))
        rows.append({"id": i, "name": p["name"], "team": p["team_short"], "pos": p["pos"], "price": p["price"],
                     "own": p["own"], "minutes": p["minutes"], "xp_next": p["xp_next"], "xp_total": p["xp_total"],
                     "status": p["status"], "chance": p["chance"],
                     "similarity": round(sim, 1), "style": style(i)})
    rows.sort(key=lambda r: -r["similarity"])
    cheaper = [r for r in rows if r["price"] < target["price"]]
    best_value = sorted(cheaper[:25], key=lambda r: -(r["similarity"] / 100 * r["xp_total"]))[:5]
    top = rows[:n]
    profiles = {i: profile(i) for i in [pid] + [r["id"] for r in top] + [r["id"] for r in best_value]}
    return {
        "target": {"id": pid, "name": target["name"], "team": target["team_short"], "pos": target["pos"],
                   "price": target["price"], "minutes": target["minutes"], "xp_total": target["xp_total"],
                   "xp_next": target["xp_next"], "style": style(pid)},
        "features": [{"key": k, "label": lab, "inverted": k in INVERT} for k, lab in spec],
        "similar": top, "cheaper": best_value, "profiles": profiles,
        "group": "goalkeepers" if keeper else (f"{target['pos']}s" if same_pos else "all outfielders"),
        "group_size": len(group), "min_minutes": MIN_MINUTES,
    }
