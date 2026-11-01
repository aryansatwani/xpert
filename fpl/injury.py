"""Injury risk from workload, and return-to-form after absences — inferred from FotMob match logs (12 months).

Absences: an in-season gap of >= GAP_DAYS between consecutive matchday-squad appearances (club, cup, Europe
or international). Off-season gaps are ignored. Graded short (<= 3 wks), medium (3-8 wks), long (8+ wks).
Caveat: suspensions or being dropped from the squad look the same as injuries in this data.

Injury risk: for every player-week we record the acute:chronic workload ratio (minutes in the last 7 days vs
the weekly average over 28 days), previous absences and age, and whether an absence began in the next 14
days. Relative risks per bucket are measured across the whole league, smoothed, and blended with published
findings (previous-absence risk uses the published figure only — see analyse()).

Return to form: minutes and rating in the first 5 club matches back, relative to the pre-absence baseline.
League-average curves per absence length, plus each player's own speed vs that curve (shrunk to average).
"""
from datetime import datetime, timedelta

GAP_DAYS = 18
RAMP_MATCHES = 5
OFFSEASON = ((6, 5), (7, 31))  # (month, day) span treated as summer break
DEFAULT_CURVES = {
    "short": [0.82, 0.9, 0.95, 0.98, 1.0],
    "medium": [0.6, 0.75, 0.85, 0.92, 0.96],
    "long": [0.45, 0.62, 0.75, 0.85, 0.92],
}
ACWR_BUCKETS = [(0, 0.8, "low"), (0.8, 1.3, "normal"), (1.3, 1.5, "high"), (1.5, 99, "spike")]
LITERATURE_RR = {
    "acwr": {"low": 1.1, "normal": 1.0, "high": 1.3, "spike": 1.7},
    "prior": {0: 0.85, 1: 1.2, 2: 1.5},
    "age": {"u24": 0.9, "24-30": 1.0, "31+": 1.25, "unknown": 1.0},
}


def bucket(days):
    return "short" if days <= 21 else ("medium" if days <= 56 else "long")


def _offseason(a, b):
    d = a
    while d <= b:
        if (d.month, d.day) >= OFFSEASON[0] and (d.month, d.day) <= OFFSEASON[1]:
            return True
        d += timedelta(days=3)
    return False


def absences(log):
    out = []
    for i in range(1, len(log)):
        a, b = log[i - 1], log[i]
        gap = (b["_t"] - a["_t"]).days
        if gap < GAP_DAYS or _offseason(a["_t"], b["_t"]):
            continue
        days = gap - 4
        out.append({"start": a["_t"], "end": b["_t"], "days": days, "bucket": bucket(days), "ret": i})
    return out


def _acwr(log, d):
    acute = sum(m["_min"] for m in log if timedelta(0) <= d - m["_t"] < timedelta(days=7))
    chronic = sum(m["_min"] for m in log if timedelta(0) <= d - m["_t"] < timedelta(days=28)) / 4
    return (acute / chronic) if chronic >= 60 else None, acute, chronic


def _acwr_bucket(x):
    if x is None:
        return None
    return next(lbl for lo, hi, lbl in ACWR_BUCKETS if lo <= x < hi)


def _age_bucket(age):
    if age is None:
        return "unknown"
    return "u24" if age < 24 else ("24-30" if age <= 30 else "31+")


def _age(data, now):
    try:
        bd = datetime.fromisoformat(data["birthDate"]["utcTime"].replace("Z", "+00:00"))
        return (now - bd).days / 365.25
    except Exception:
        return None


def _returns(log, abs_list):
    """Per absence: minutes ratio and rating diff for matches 1..RAMP_MATCHES after returning."""
    out = []
    for ab in abs_list:
        before = [m for m in log if ab["start"] - timedelta(days=70) <= m["_t"] <= ab["start"] and m["_c"] != "INT"]
        if len(before) < 3:
            continue
        base_min = sum(m["_min"] for m in before) / len(before)
        rated = [m["_rating"] for m in before if m["_rating"]]
        base_r = sum(rated) / len(rated) if rated else None
        if base_min < 30:
            continue
        after = [m for m in log[ab["ret"]:] if m["_c"] != "INT"][:RAMP_MATCHES]
        out.append({"bucket": ab["bucket"], "days": ab["days"],
                    "from": ab["start"].strftime("%d %b %y"), "to": ab["end"].strftime("%d %b %y"),
                    "games": [{"date": m["_t"].strftime("%d %b"), "comp": m["_c"], "mins": m["_min"], "start": m["_start"],
                               "rating": m["_rating"]} for m in after],
                    "base_mins": round(base_min, 1),
                    "mins": [min(1.5, m["_min"] / base_min) for m in after],
                    "rating": [(m["_rating"] - base_r) if (m["_rating"] and base_r) else None for m in after]})
    return out


def analyse(raws, birth, now):
    """raws: {fpl_id: workload.raw_profile(...)}; birth: {fpl_id: fotmob playerData}. Returns model + per-player."""
    for raw in raws.values():
        for m in raw["log"]:
            try:
                m["_rating"] = float((m.get("ratingProps") or {}).get("rating") or 0) or None
            except (TypeError, ValueError):
                m["_rating"] = None

    per, weeks = {}, []
    for eid, raw in raws.items():
        log = raw["log"]
        abs_list = absences(log)
        age = _age(birth.get(eid) or {}, now)
        per[eid] = {"abs": abs_list, "returns": _returns(log, abs_list), "age": age}
        if len(log) < 5:
            continue
        d = log[0]["_t"] + timedelta(days=28)
        while d < now - timedelta(days=14):
            x, _, _ = _acwr(log, d)
            prior = sum(1 for a in abs_list if a["start"] < d)
            event = any(d < a["start"] <= d + timedelta(days=14) for a in abs_list)
            in_absence = any(a["start"] <= d < a["end"] for a in abs_list)
            if x is not None and not in_absence:
                weeks.append((_acwr_bucket(x), min(prior, 2), _age_bucket(age), event))
            d += timedelta(days=7)

    base = (sum(w[3] for w in weeks) / len(weeks)) if weeks else 0.04

    def rr(idx):
        groups = {}
        for w in weeks:
            g = groups.setdefault(w[idx], [0, 0])
            g[0] += 1; g[1] += w[3]
        k = 40  # pseudo player-weeks at the base rate
        return {key: round(((ev + k * base) / (n + k)) / base, 3) for key, (n, ev) in groups.items()} if base else {}

    # Match minutes alone (no training load) and absence detection that also catches suspensions/droppings
    # bias the measured effects towards no effect, so each relative risk is a geometric blend of what this
    # data shows and published findings (ACWR spikes ~1.7x, prior injury ~1.5x, 31+ ~1.25x).
    # Previous absences: the measured effect runs backwards (squad players who get dropped look "absent" a lot
    # but rarely get hurt), so that factor uses the published figure alone.
    data_rr = {"acwr": rr(0), "prior": rr(1), "age": rr(2)}
    blended = {f: {k: round((data_rr[f].get(k, 1.0) * lit) ** 0.5, 3) if f != "prior" else lit
                   for k, lit in LITERATURE_RR[f].items()}
               for f in LITERATURE_RR}
    risk_model = {"base_14d": round(base, 4), **blended, "measured": data_rr, "literature": LITERATURE_RR,
                  "player_weeks": len(weeks)}

    # league return-to-form curves per absence length
    curves, rating_curves, samples = {}, {}, {}
    all_returns = [r for p in per.values() for r in p["returns"]]
    for b, default in DEFAULT_CURVES.items():
        rs = [r for r in all_returns if r["bucket"] == b]
        samples[b] = len(rs)
        c, rc = [], []
        for k in range(RAMP_MATCHES):
            vals = [r["mins"][k] for r in rs if len(r["mins"]) > k]
            rv = [r["rating"][k] for r in rs if len(r["rating"]) > k and r["rating"][k] is not None]
            n = len(vals)
            # shrink towards the default curve with 10 pseudo-returns
            c.append(round(min(1.0, (sum(vals) + 10 * default[k]) / (n + 10)), 3))
            rc.append(round(sum(rv) / len(rv), 3) if len(rv) >= 10 else 0.0)
        curves[b], rating_curves[b] = c, rc

    for eid, p in per.items():
        rels = []
        for r in p["returns"]:
            cur = curves[r["bucket"]]
            k = min(3, len(r["mins"]))
            if k:
                rels.append(sum(r["mins"][i] / cur[i] for i in range(k)) / k)
        p["speed"] = round((sum(rels) + 2 * 1.0) / (len(rels) + 2), 3)  # shrunk to league average (1.0)
        p["n_returns"] = len(rels)

    return {"risk_model": risk_model, "curves": curves, "rating_curves": rating_curves,
            "curve_samples": samples, "per": per}


def player_state(eid, raw, inj, now, fpl_el, injury_return):
    """Current risk + return-to-form state for one player."""
    p = inj["per"].get(eid)
    if not p:
        return None
    rm = inj["risk_model"]
    x, acute, chronic = _acwr(raw["log"], now)
    ab = _acwr_bucket(x)
    prior = min(sum(1 for a in p["abs"] if a["start"] > now - timedelta(days=365)), 2)
    rr = rm["acwr"].get(ab, 1.0) if ab else 1.0
    rr *= rm["prior"].get(prior, 1.0) * rm["age"].get(_age_bucket(p["age"]), 1.0)
    hazard_gw = min(0.25, rm["base_14d"] * rr / 2)  # ~one GW per week

    # return-to-form state
    log = raw["log"]
    last_played = next((m for m in reversed(log) if m["_min"] > 0), None)
    state, bucket_now, k_next = None, None, None
    # suspensions don't need a physical ramp-up
    out_now = fpl_el["status"] in ("i", "n") or (fpl_el["status"] != "s" and fpl_el["chance_of_playing_next_round"] is not None
                                                  and fpl_el["chance_of_playing_next_round"] <= 25)
    if out_now and last_played:
        expected_back = injury_return or (now + timedelta(days=14))
        days_out = (expected_back - last_played["_t"]).days
        bucket_now, k_next, state = bucket(max(days_out, 7)), 1, "out"
    elif p["abs"] and p["abs"][-1]["end"] > now - timedelta(days=45):
        last_abs = p["abs"][-1]
        played_since = sum(1 for m in log[last_abs["ret"]:] if m["_c"] != "INT")
        if played_since < RAMP_MATCHES:
            bucket_now, k_next, state = last_abs["bucket"], played_since + 1, "returning"

    speed = p["speed"]
    if p["n_returns"] >= 2:
        speed_label = ("Hits the ground running" if speed >= 1.08 else
                       "Slow to rebuild after injury" if speed <= 0.92 else "Typical recovery")
    elif p["n_returns"] == 1:
        speed_label = "Typical recovery (one past absence)"
    else:
        speed_label = "No recent absences to judge"
    risk_label = "High" if rr >= 1.8 else ("Elevated" if rr >= 1.35 else "Normal")
    return {
        "acwr": round(x, 2) if x is not None else None, "acute_mins": acute, "chronic_weekly_mins": round(chronic),
        "acwr_band": ab, "absences_12m": len([a for a in p["abs"] if a["start"] > now - timedelta(days=365)]),
        "absences": [{"from": a["start"].strftime("%d %b %y"), "to": a["end"].strftime("%d %b %y"),
                      "days": a["days"], "bucket": a["bucket"]} for a in p["abs"][-5:]],
        "age": round(p["age"], 1) if p["age"] else None,
        "risk_rr": round(rr, 2), "risk_label": risk_label, "hazard_gw": round(hazard_gw, 4),
        "speed": speed, "speed_label": speed_label, "n_returns": p["n_returns"],
        "returns": [{k: r[k] for k in ("bucket", "days", "from", "to", "games", "base_mins")} |
                    {"mins": [round(x, 3) for x in r["mins"]]} for r in p["returns"]],
        "first_back": round(sum(r["mins"][0] for r in p["returns"] if r["mins"]) /
                            max(1, sum(1 for r in p["returns"] if r["mins"])), 3) if p["returns"] else None,
        "state": state, "bucket_now": bucket_now, "k_next": k_next,
    }


def ramp(inj, st, k):
    """(minutes multiplier, output multiplier) for the k-th match back (1-based)."""
    if not st or not st["bucket_now"] or k is None or k > RAMP_MATCHES:
        return 1.0, 1.0
    base = inj["curves"][st["bucket_now"]][k - 1]
    mm = 1 - (1 - base) / max(st["speed"], 0.5)
    rd = inj["rating_curves"][st["bucket_now"]][k - 1]
    return max(0.3, min(1.0, mm)), max(0.8, min(1.05, 1 + 0.08 * rd))
