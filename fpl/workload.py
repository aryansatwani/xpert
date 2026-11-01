"""All-competition workload, role and load-resilience analysis (FotMob match logs + ESPN/FotMob fixtures).

Load resilience (per player, last 12 months, club + international):
  A club match is "congested" when the player's previous match was <= 3.5 days earlier or they had
  played >= 150 minutes in the previous 7 days. We compare congested vs normal-rest matches on
    * start rate                    -> does the manager rotate the player under load?
    * minutes per start             -> subbed off earlier?
    * goals+assists /90, FotMob rating -> does output drop?
  Each comparison is shrunk towards the league-wide average effect (computed from all players),
  so small samples don't produce extreme multipliers.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone

CONGESTED_REST_DAYS = 3.5
CONGESTED_MINS_7D = 150
SHRINK_MATCHES = 5          # pseudo-matches of league-average behaviour
SHRINK_MINUTES = 450        # pseudo-minutes for G+A/90
INTL_KEYWORDS = ("world cup", "nations league", "qualification", "euro", "africa cup", "copa america",
                 "gold cup", "asian cup", "international")
EUROPE = ("champions league", "europa league", "conference league")
CUPS = ("efl cup", "fa cup", "carabao", "league cup")

POS_LABEL = {11: "GK", 32: "RB", 33: "CB", 34: "CB", 35: "CB", 36: "CB", 37: "CB", 38: "LB",
             72: "RM/RWB", 78: "LM/LWB", 82: "RW", 83: "RW", 84: "RW", 85: "CAM", 86: "CAM", 87: "LW", 88: "LW",
             103: "RW", 107: "LW"}


def pos_label(code):
    if code is None:
        return None
    if code in POS_LABEL:
        return POS_LABEL[code]
    if code < 20: return "GK"
    if code < 50: return "DEF"
    if code < 70: return "DM"
    if code < 80: return "CM"
    if code < 100: return "AM"
    return "ST"


def pos_level(code):
    """Attacking depth of a pitch slot: 0 GK .. 5 striker."""
    if code is None: return None
    if code < 20: return 0
    if code < 50: return 1
    if code < 70: return 2
    if code < 80: return 3 if code not in (72, 78) else 3.5
    if code < 100: return 4
    return 5 if code not in (103, 107) else 4.5


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _competitive(m):
    return "friendl" not in (m.get("leagueName") or "").lower()


def _national_team(matches, club_id=None):
    def intl(m):
        ln = (m.get("leagueName") or "").lower()
        return any(k in ln for k in INTL_KEYWORDS) and not any(k in ln for k in EUROPE)
    c = Counter(m["teamId"] for m in matches if intl(m) and m.get("teamId") != club_id)
    return c.most_common(1)[0][0] if c else None


def comp_of(m, nat_id):
    if m.get("teamId") == nat_id:
        return "INT"
    ln = (m.get("leagueName") or "").lower()
    if ln == "premier league":
        return "PL"
    if any(k in ln for k in EUROPE):
        return "EUR"
    if any(k in ln for k in CUPS):
        return "CUP"
    return "LEAGUE"  # another club league (e.g. before a transfer to the PL)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def raw_profile(fm, now):
    """Per-player stats from the FotMob log. fm = {"member":..., "data": playerData}."""
    d = fm.get("data") or {}
    log = [m for m in (d.get("recentMatches") or []) if _competitive(m) and m.get("matchDate")]
    for m in log:
        m["_t"] = _dt(m["matchDate"]["utcTime"])
    log = [m for m in log if m["_t"] <= now and m["_t"] >= now - timedelta(days=365)]
    log.sort(key=lambda m: m["_t"])
    nat = _national_team(log, (d.get("primaryTeam") or {}).get("teamId"))
    for m in log:
        m["_c"] = comp_of(m, nat)
        m["_start"] = m.get("lineupPositionId") is not None
        m["_min"] = m.get("minutesPlayed") or 0

    cong = {"n": 0, "starts": 0, "mins": 0, "start_mins": 0, "ga": 0, "ratings": []}
    norm = {"n": 0, "starts": 0, "mins": 0, "start_mins": 0, "ga": 0, "ratings": []}
    pre = {"n": 0, "starts": 0, "start_mins": 0}       # PL match with a cup/European game <= 3.5 days later
    pre_base = {"n": 0, "starts": 0, "start_mins": 0}  # PL match with no midweek game straight after
    played = [m for m in log if m["_min"] > 0]
    club = [m for m in log if m["_c"] != "INT"]
    for j, m in enumerate(club):
        if m["_c"] != "PL":
            continue
        nxt = club[j + 1] if j + 1 < len(club) else None
        b = pre if (nxt and nxt["_c"] in ("EUR", "CUP") and
                    (nxt["_t"] - m["_t"]).total_seconds() / 86400 <= CONGESTED_REST_DAYS) else pre_base
        b["n"] += 1
        if m["_start"]:
            b["starts"] += 1
            b["start_mins"] += m["_min"]
    for m in log:
        if m["_c"] == "INT":
            continue
        prev = [p for p in played if p["_t"] < m["_t"]]
        if not prev:
            continue
        rest = (m["_t"] - prev[-1]["_t"]).total_seconds() / 86400
        load7 = sum(p["_min"] for p in prev if m["_t"] - p["_t"] <= timedelta(days=7))
        b = cong if (rest <= CONGESTED_REST_DAYS or load7 >= CONGESTED_MINS_7D) else norm
        b["n"] += 1
        if m["_start"]:
            b["starts"] += 1
            b["start_mins"] += m["_min"]
            r = _f((m.get("ratingProps") or {}).get("rating"))
            if r:
                b["ratings"].append(r)
        b["mins"] += m["_min"]
        b["ga"] += (m.get("goals") or 0) + (m.get("assists") or 0)
    return {"log": log, "nat": nat, "cong": cong, "norm": norm, "pre": pre, "pre_base": pre_base}


def _pre_ratio(raw):
    p, b = raw["pre"], raw["pre_base"]
    if not p["n"] or not b["n"] or not b["starts"]:
        return None
    sr = lambda x: x["starts"] / x["n"]
    mps = lambda x: x["start_mins"] / x["starts"] if x["starts"] else 0
    return (sr(p) / sr(b)) * ((mps(p) / mps(b)) if p["starts"] and mps(b) else 1.0)


def population_priors(raws):
    """League-average congested-vs-normal effects, from players with decent samples in both buckets."""
    sr, mr, gr, rd = [], [], [], []
    for r in raws:
        c, n = r["cong"], r["norm"]
        if c["n"] >= 4 and n["n"] >= 4 and n["starts"] >= 3:
            sr.append((c["starts"] / c["n"]) / (n["starts"] / n["n"]))
            if c["starts"] >= 2:
                mr.append((c["start_mins"] / c["starts"]) / (n["start_mins"] / n["starts"]))
            if c["mins"] >= 270 and n["mins"] >= 270 and n["ga"] > 0:
                gr.append((c["ga"] / c["mins"]) / (n["ga"] / n["mins"]))
            if c["ratings"] and n["ratings"]:
                rd.append(sum(c["ratings"]) / len(c["ratings"]) - sum(n["ratings"]) / len(n["ratings"]))
    med = lambda xs, d: sorted(xs)[len(xs) // 2] if len(xs) >= 10 else d
    # pre-midweek rest: pooled over players with a few such matches (mean, as most regulars sit at 1.0)
    pr = [x for x in (_pre_ratio(r) for r in raws if r["pre"]["n"] >= 3 and r["pre_base"]["starts"] >= 3) if x is not None]
    return {"start_ratio": min(1.0, med(sr, 0.85)), "mins_ratio": min(1.0, med(mr, 0.97)),
            "ga_ratio": med(gr, 0.97), "rating_diff": med(rd, -0.05), "n_players": len(sr),
            "pre_ratio": round(min(1.0, sum(pr) / len(pr)), 3) if len(pr) >= 10 else 0.95, "pre_players": len(pr)}


def resilience(raw, pri):
    c, n = raw["cong"], raw["norm"]
    k = SHRINK_MATCHES
    norm_sr = (n["starts"] + 0.5) / (n["n"] + 1) if n["n"] else 0.5
    cong_sr = (c["starts"] + k * norm_sr * pri["start_ratio"]) / (c["n"] + k)
    start_ratio = max(0.3, min(1.1, cong_sr / max(norm_sr, 0.05)))

    norm_mps = n["start_mins"] / n["starts"] if n["starts"] else 85
    cong_mps = (c["start_mins"] + k * norm_mps * pri["mins_ratio"]) / (c["starts"] + k)
    mins_ratio = max(0.6, min(1.05, cong_mps / max(norm_mps, 1)))

    norm_ga90 = n["ga"] / n["mins"] * 90 if n["mins"] >= 180 else None
    if norm_ga90 and norm_ga90 > 0.05:
        prior_ga90 = norm_ga90 * pri["ga_ratio"]
        cong_ga90 = (c["ga"] + prior_ga90 * SHRINK_MINUTES / 90) / (c["mins"] + SHRINK_MINUTES) * 90
        ga_ratio = max(0.6, min(1.4, cong_ga90 / norm_ga90))
    else:
        ga_ratio = pri["ga_ratio"]

    if c["ratings"] and n["ratings"]:
        raw_diff = sum(c["ratings"]) / len(c["ratings"]) - sum(n["ratings"]) / len(n["ratings"])
        w = min(len(c["ratings"]), len(n["ratings"]))
        rating_diff = (w * raw_diff + k * pri["rating_diff"]) / (w + k)
    else:
        rating_diff = pri["rating_diff"]

    # rested before a midweek cup/European game? shrink towards the league average with k pseudo-matches
    p, b = raw["pre"], raw["pre_base"]
    own = _pre_ratio(raw)
    pre_mult = pri["pre_ratio"] if own is None else (p["n"] * own + k * pri["pre_ratio"]) / (p["n"] + k)
    pre_mult = max(0.4, min(1.05, pre_mult))

    min_mult = max(0.4, min(1.05, start_ratio * mins_ratio))
    perf_mult = max(0.85, min(1.12, ga_ratio ** 0.5 * (1 + 0.04 * rating_diff)))
    # labels are relative to the league-average congestion effect
    pop_min = pri["start_ratio"] * pri["mins_ratio"]
    pop_perf = max(0.85, min(1.12, pri["ga_ratio"] ** 0.5 * (1 + 0.04 * pri["rating_diff"])))
    if c["n"] < 6:
        label = "Limited congested-match data"
    elif min_mult < pop_min - 0.12:
        label = "Rotated under heavy load"
    elif perf_mult < pop_perf - 0.05:
        label = "Output drops under heavy load"
    elif perf_mult > pop_perf + 0.05 and min_mult >= pop_min - 0.05:
        label = "Thrives under heavy load"
    else:
        label = "Handles heavy load"
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None
    return {
        "label": label, "min_mult": round(min_mult, 3), "perf_mult": round(perf_mult, 3),
        "pre_mult": round(pre_mult, 3), "pre_matches": p["n"],
        "pre_start_rate": round(p["starts"] / p["n"], 2) if p["n"] else None,
        "base_start_rate": round(b["starts"] / b["n"], 2) if b["n"] else None,
        "congested_matches": c["n"], "normal_matches": n["n"],
        "start_rate_congested": round(c["starts"] / c["n"], 2) if c["n"] else None,
        "start_rate_normal": round(n["starts"] / n["n"], 2) if n["n"] else None,
        "ga90_congested": round(c["ga"] / c["mins"] * 90, 2) if c["mins"] >= 90 else None,
        "ga90_normal": round(norm_ga90, 2) if norm_ga90 is not None else None,
        "rating_congested": avg(c["ratings"]), "rating_normal": avg(n["ratings"]),
    }


def _parse_return(text, now):
    """FotMob 'expectedReturn' text -> date (or None). e.g. 'Early November 2026', 'Mid October 2026'."""
    if not text:
        return None
    parts = text.split()
    day = {"early": 5, "mid": 15, "late": 25}.get(parts[0].lower()) if parts else None
    try:
        if day and len(parts) >= 3:
            return datetime.strptime(f"{day} {parts[1]} {parts[2]}", "%d %B %Y").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return None


def season_profile(raw, member, season_start, now, club_fotmob_id):
    log = raw["log"]
    season = [m for m in log if m["_t"] >= season_start]
    by_comp = {}
    for m in season:
        b = by_comp.setdefault(m["_c"], {"apps": 0, "starts": 0, "mins": 0, "goals": 0, "assists": 0})
        if m["_min"] > 0:
            b["apps"] += 1
        b["starts"] += m["_start"]
        b["mins"] += m["_min"]
        b["goals"] += m.get("goals") or 0
        b["assists"] += m.get("assists") or 0
    club = [m for m in log if m["_c"] != "INT"]
    last8 = club[-8:]
    pl6 = [m for m in club if m["_c"] == "PL"][-6:]
    club_starts = [m for m in club if m["_start"]]
    recent_codes = [m["lineupPositionId"] for m in club_starts[-5:]]
    usual_codes = [m["lineupPositionId"] for m in club_starts]
    recent_mode = Counter(recent_codes).most_common(1)[0] if recent_codes else (None, 0)
    usual_mode = Counter(usual_codes).most_common(1)[0][0] if usual_codes else None
    role_shift = 0.0
    if recent_mode[0] is not None and usual_mode is not None and recent_mode[1] >= 3:
        role_shift = (pos_level(recent_mode[0]) or 0) - (pos_level(usual_mode) or 0)

    inj = (member or {}).get("injury") or {}
    ret = _parse_return(inj.get("expectedReturn"), now)
    last_played = next((m for m in reversed(log) if m["_min"] > 0), None)
    in_window = lambda days: [m for m in log if now - m["_t"] <= timedelta(days=days)]
    return {
        "by_comp": by_comp,
        "mins_7d": sum(m["_min"] for m in in_window(7)),
        "mins_14d": sum(m["_min"] for m in in_window(14)),
        "intl_mins_10d": sum(m["_min"] for m in in_window(10) if m["_c"] == "INT"),
        "intl_matches_10d": sum(1 for m in in_window(10) if m["_c"] == "INT" and m["_min"] > 0),
        "club_start_rate_8": round(sum(m["_start"] for m in last8) / len(last8), 2) if last8 else None,
        "pl_start_share": round(sum(m["_start"] for m in pl6) / len(pl6), 2) if pl6 else None,
        "cup_starts_benched_pl": bool(pl6) and sum(m["_start"] for m in pl6) / len(pl6) < 0.4
                                 and sum(m["_start"] for m in club[-8:] if m["_c"] in ("CUP", "EUR")) >= 2,
        "recent_role": pos_label(recent_mode[0]), "usual_role": pos_label(usual_mode), "role_shift": role_shift,
        "fit_recent": any(m["_min"] >= 60 for m in log[-2:]),
        "last_played": last_played["_t"].isoformat() if last_played else None,
        "injury_text": inj.get("expectedReturn"), "injury_return": ret.isoformat() if ret else None,
        "recent": [{"date": m["_t"].strftime("%d %b"), "comp": m["_c"], "league": m.get("leagueName"),
                    "team": m.get("teamName"), "opp": m.get("opponentTeamName"),
                    "mins": m["_min"], "start": m["_start"], "bench": bool(m.get("onBench")),
                    "pos": pos_label(m.get("lineupPositionId")),
                    "rating": _f((m.get("ratingProps") or {}).get("rating")),
                    "g": m.get("goals") or 0, "a": m.get("assists") or 0} for m in reversed(log[-10:])],
    }


def home_away(raw):
    """Club-match (league, cups, Europe) home vs away output over the last 12 months."""
    out = {}
    for side, flag in (("home", True), ("away", False)):
        ms = [m for m in raw["log"] if m["_c"] != "INT" and bool(m.get("isHomeTeam")) == flag]
        mins = sum(m["_min"] for m in ms)
        ga = sum((m.get("goals") or 0) + (m.get("assists") or 0) for m in ms)
        rated = [r for r in (_f((m.get("ratingProps") or {}).get("rating")) for m in ms if m["_min"] > 0) if r]
        out[side] = {"matches": sum(1 for m in ms if m["_min"] > 0), "mins": mins,
                     "ga90": round(ga / mins * 90, 3) if mins >= 270 else None,
                     "rating": round(sum(rated) / len(rated), 2) if rated else None}
    return out


# --------------------------------------------------------------------------- team calendars

def team_calendars(fx_by_team, espn_sched, fotmob_teams, now):
    """{fpl_team_id: sorted [(datetime, comp, label)]} merging PL fixtures, ESPN cup/Europe and FotMob fixtures."""
    cal = {}
    for tid in fx_by_team:
        items = []
        for gw, fl in fx_by_team[tid].items():
            for f in fl:
                if f.get("kickoff"):
                    items.append((f["kickoff"], "PL", f"PL GW{gw}"))
        for e in espn_sched.get(tid, []):
            items.append((e["date"], e["comp"], f'{e["comp"]} v {e["opp"]}'))
        tj = fotmob_teams.get(tid) or {}
        for f in (tj.get("fixtures", {}).get("allFixtures", {}).get("fixtures") or []):
            name = (f.get("tournament") or {}).get("name", "")
            if not name or "friendl" in name.lower() or name == "Premier League":
                continue
            try:
                t = _dt(f["status"]["utcTime"])
            except Exception:
                continue
            if abs((t - now).days) > 120:
                continue
            if not any(abs((t - x[0]).total_seconds()) < 36 * 3600 for x in items):  # dedupe vs ESPN
                opp = (f.get("opponent") or {}).get("name", "")
                comp = "EUR" if any(k in name.lower() for k in EUROPE) else ("CUP" if any(k in name.lower() for k in CUPS) else name)
                items.append((t, comp, f"{name} v {opp}"))
        cal[tid] = sorted(items, key=lambda x: x[0])
    return cal


def fixture_context(cal, kickoff):
    """Rest before / after a PL kickoff, and the neighbouring non-PL matches."""
    before = [x for x in cal if x[0] < kickoff - timedelta(hours=6)]
    after = [x for x in cal if x[0] > kickoff + timedelta(hours=6)]
    prev, nxt = (before[-1] if before else None), (after[0] if after else None)
    rest = (kickoff - prev[0]).total_seconds() / 86400 if prev else None
    gap_after = (nxt[0] - kickoff).total_seconds() / 86400 if nxt else None
    notes = []
    if prev and prev[1] != "PL" and rest is not None and rest <= 4:
        notes.append(f"{prev[2]} {rest:.0f}d before")
    if nxt and nxt[1] != "PL" and gap_after is not None and gap_after <= 4:
        notes.append(f"{nxt[2]} {gap_after:.0f}d after")
    return {"rest": rest, "gap_after": gap_after,
            "congested": rest is not None and rest <= CONGESTED_REST_DAYS, "notes": notes,
            "next_comp": nxt[1] if nxt else None, "next_label": nxt[2] if nxt else None,
            "prev_comp": prev[1] if prev else None, "prev_label": prev[2] if prev else None}
