"""F1 Fantasy projections.

Every remaining race weekend is simulated a few thousand times:
  qualifying  -> each driver's 2026 qualifying pace (recency-weighted, shrunk to the field) + how this driver
                 and this team usually go at this circuit and on this *type* of circuit, plus noise measured
                 from how much qualifying results actually scatter this season;
  grid        -> the qualifying order;
  race        -> a blend of the grid slot and race pace.  How much the grid matters is measured per circuit from
                 2014+ history (Monaco/Singapore: the grid is almost the result; Interlagos/Spa: lots of movement);
  retirements -> team reliability this season, shrunk to the circuit's historical retirement rate;
  sprint      -> the same again on sprint weekends (shorter race, grid matters more, fewer retirements).
Fantasy points (2026 rules) are then scored on every simulated weekend and averaged.
"""
import math
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

from . import data

SEASON = 2026
HISTORY_FROM = 2014
N_SIMS = 4000
# tuned on a walk-forward back-test of the 2026 season (see f1/track.py)
NOISE_SCALE = 0.65  # multiplies the measured qualifying/race scatter
SHRINK_Q = 2.5      # races of evidence before a driver's own qualifying pace dominates the team-mate prior
SHRINK_DELTA = 3.0  # same for race-craft
DNF_K = 12.0        # starts of evidence before a team's own retirement rate dominates

QUALI_PTS = [10, 9, 8, 7, 6, 5, 4, 3, 2, 1]
SPRINT_PTS = [8, 7, 6, 5, 4, 3, 2, 1]
RACE_PTS = [25, 18, 15, 12, 10, 8, 6, 4, 2, 1]
DNF_PTS = -20
FASTEST_LAP = {"race": 10, "sprint": 5}
DOTD = 10
TRANSFER_HIT = 10
FT_PER_RACE, FT_MAX = 2, 3
CHIPS = ["limitless", "wildcard", "extra_drs", "autopilot", "no_negative", "final_fix"]
CHIP_NAMES = {"limitless": "Limitless", "wildcard": "Wildcard", "extra_drs": "Extra DRS Boost",
              "autopilot": "Autopilot", "no_negative": "No Negative", "final_fix": "Final Fix"}

# what kind of track each circuit is: team strengths carry over between similar tracks
CIRCUIT_TYPE = {
    "albert_park": "flowing", "shanghai": "downforce", "suzuka": "flowing", "miami": "street", "villeneuve": "power",
    "monaco": "street", "catalunya": "downforce", "red_bull_ring": "power", "silverstone": "flowing", "spa": "power",
    "hungaroring": "downforce", "zandvoort": "downforce", "monza": "power", "madring": "street", "baku": "street",
    "sepang": "flowing", "marina_bay": "street", "americas": "flowing", "rodriguez": "power", "interlagos": "flowing",
    "vegas": "street", "losail": "flowing", "yas_marina": "downforce", "bahrain": "downforce", "jeddah": "street",
    "imola": "downforce",
}
TYPE_TEXT = {"street": "street circuit (walls, few overtakes, safety cars)",
             "power": "power track (long straights, top speed matters)",
             "downforce": "twisty, high-downforce track (corners matter more than straights)",
             "flowing": "fast, flowing track (high-speed corners)"}
TRACK_MAP = {
    "albert_park": "au-1953", "shanghai": "cn-2004", "suzuka": "jp-1962", "miami": "us-2022", "villeneuve": "ca-1978",
    "monaco": "mc-1929", "catalunya": "es-1991", "red_bull_ring": "at-1969", "silverstone": "gb-1948", "spa": "be-1925",
    "hungaroring": "hu-1986", "zandvoort": "nl-1948", "monza": "it-1922", "madring": "es-2026", "baku": "az-2016",
    "sepang": "my-1999", "marina_bay": "sg-2008", "americas": "us-2012", "rodriguez": "mx-1962", "interlagos": "br-1940",
    "vegas": "us-2023", "losail": "qa-2004", "yas_marina": "ae-2009", "bahrain": "bh-2002", "jeddah": "sa-2021",
    "imola": "it-1953",
}
COUNTRY_ISO = {
    "Australia": "au", "China": "cn", "Japan": "jp", "USA": "us", "United States": "us", "Canada": "ca", "Monaco": "mc",
    "Spain": "es", "Austria": "at", "UK": "gb", "United Kingdom": "gb", "Great Britain": "gb", "Belgium": "be",
    "Hungary": "hu", "Netherlands": "nl", "Italy": "it", "Azerbaijan": "az", "Malaysia": "my", "Singapore": "sg",
    "Mexico": "mx", "Brazil": "br", "Qatar": "qa", "UAE": "ae", "United Arab Emirates": "ae", "Bahrain": "bh",
    "Saudi Arabia": "sa", "France": "fr", "Germany": "de", "Finland": "fi", "Denmark": "dk", "Thailand": "th",
    "Argentina": "ar", "New Zealand": "nz", "Switzerland": "ch", "Poland": "pl", "Russia": "ru", "Sweden": "se",
    "Portugal": "pt", "Turkey": "tr", "Israel": "il", "India": "in", "South Africa": "za", "Ireland": "ie",
}
NATIONALITY_ISO = {
    "British": "gb", "Dutch": "nl", "Monegasque": "mc", "Spanish": "es", "Mexican": "mx", "Australian": "au",
    "German": "de", "French": "fr", "Finnish": "fi", "Canadian": "ca", "Japanese": "jp", "Thai": "th", "Chinese": "cn",
    "Danish": "dk", "American": "us", "Italian": "it", "New Zealander": "nz", "Brazilian": "br", "Argentine": "ar",
    "Argentinian": "ar", "Swiss": "ch", "Polish": "pl", "Belgian": "be", "Austrian": "at",
}
# fantasy team names -> Ergast constructor ids (fallback; the mapping is normally learned from driver codes)
TEAM_IDS = {"Alpine": "alpine", "Aston Martin": "aston_martin", "Audi": "audi", "Cadillac": "cadillac",
            "Ferrari": "ferrari", "Haas F1 Team": "haas", "McLaren": "mclaren", "Mercedes": "mercedes",
            "Racing Bulls": "rb", "Red Bull Racing": "red_bull", "Williams": "williams"}
TEAM_COLOURS = {"mercedes": "#27f4d2", "ferrari": "#e8002d", "mclaren": "#ff8000", "red_bull": "#3671c6",
                "aston_martin": "#229971", "alpine": "#0093cc", "williams": "#64c4ff", "rb": "#6692ff",
                "haas": "#b6babd", "audi": "#bb0a30", "cadillac": "#c8b273"}


def _dnf(row):
    s = row.get("status", "")
    return not (s == "Finished" or s == "Lapped" or s.startswith("+"))


def _num(x, default=None):
    try:
        return int(x)
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------------ history
def _history():
    """Every race 2014..last season plus this season: grid, finish, status per driver and team."""
    rows = []
    for y in range(HISTORY_FROM, SEASON + 1):
        try:
            races = data.results(y)
        except Exception:
            continue
        for r in races:
            cid = r["Circuit"]["circuitId"]
            for x in r.get("Results", []):
                rows.append({
                    "season": y, "round": int(r["round"]), "circuit": cid, "driver": x["Driver"]["driverId"],
                    "code": x["Driver"].get("code"), "team": x["Constructor"]["constructorId"],
                    "grid": _num(x.get("grid")) or None, "pos": _num(x.get("position")), "dnf": _dnf(x),
                    "dns": x.get("status") == "Did not start" or x.get("positionText") == "W",
                })
    return rows


def _circuit_profiles(hist):
    """Per circuit: how strongly the grid decides the result, how much the order shuffles, how often cars retire."""
    by = defaultdict(list)
    for r in hist:
        by[(r["circuit"], r["season"], r["round"])].append(r)
    per = defaultdict(lambda: {"rho": [], "moves": [], "dnf": [], "starts": 0, "pole_wins": 0, "races": 0,
                               "by_grid": defaultdict(list), "winners": []})
    for (cid, season, rnd), rs in by.items():
        p = per[cid]
        fin = [r for r in rs if not r["dnf"] and r["grid"] and r["pos"]]
        starters = [r for r in rs if not r["dns"]]
        if len(fin) >= 8:
            g = np.array([r["grid"] for r in fin], float)
            f = np.array([r["pos"] for r in fin], float)
            rg, rf = g.argsort().argsort(), f.argsort().argsort()
            p["rho"].append(float(np.corrcoef(rg, rf)[0, 1]))
            p["moves"].append(float(np.mean(np.abs(rg - rf))))
        p["dnf"].append(sum(r["dnf"] for r in starters) / max(1, len(starters)))
        p["races"] += 1
        win = next((r for r in rs if r["pos"] == 1), None)
        if win:
            p["pole_wins"] += win["grid"] == 1
            p["winners"].append({"season": season, "driver": win["driver"], "code": win["code"], "team": win["team"],
                                 "grid": win["grid"]})
        for r in rs:
            if r["grid"] and not r["dns"]:
                p["by_grid"][min(r["grid"], 20)].append(None if r["dnf"] else r["pos"])
    all_rho = [x for p in per.values() for x in p["rho"]]
    all_mv = [x for p in per.values() for x in p["moves"]]
    all_dnf = [x for p in per.values() for x in p["dnf"]]
    g_rho, g_mv, g_dnf = float(np.mean(all_rho)), float(np.mean(all_mv)), float(np.mean(all_dnf))
    out = {}
    for cid, p in per.items():
        n = len(p["rho"])
        k = 3.0  # races of evidence before the circuit's own number dominates
        rho = (sum(p["rho"]) + k * g_rho) / (n + k)
        mv = (sum(p["moves"]) + k * g_mv) / (n + k)
        dnf = (sum(p["dnf"]) + k * g_dnf) / (len(p["dnf"]) + k)
        curve = []
        for gpos in range(1, 21):
            res = p["by_grid"].get(gpos, [])
            fins = [x for x in res if x]
            curve.append({"grid": gpos, "n": len(res), "avg_finish": round(float(np.mean(fins)), 1) if fins else None,
                          "dnf": round(1 - len(fins) / len(res), 2) if res else None,
                          "win": round(sum(1 for x in fins if x == 1) / len(res), 2) if res else None,
                          "podium": round(sum(1 for x in fins if x <= 3) / len(res), 2) if res else None})
        out[cid] = {"rho": rho, "moves": mv, "dnf": dnf, "races": p["races"], "measured": n,
                    "pole_win_rate": round(p["pole_wins"] / max(1, p["races"]), 2),
                    "winners": sorted(p["winners"], key=lambda w: -w["season"])[:8], "grid_curve": curve}
    out["_global"] = {"rho": g_rho, "moves": g_mv, "dnf": g_dnf}
    return out


def _season_means(hist):
    """Average grid and finish per (season, driver) and per (season, team): the baseline circuit form is measured against."""
    acc = defaultdict(lambda: [0.0, 0, 0.0, 0])
    for r in hist:
        if r["dns"]:
            continue
        for key in (("d", r["season"], r["driver"]), ("t", r["season"], r["team"])):
            a = acc[key]
            if r["grid"]:
                a[0] += r["grid"]; a[1] += 1
            if not r["dnf"] and r["pos"]:
                a[2] += r["pos"]; a[3] += 1
    return {k: (a[0] / a[1] if a[1] else None, a[2] / a[3] if a[3] else None) for k, a in acc.items()}


def _circuit_form(hist, means, circuit, kind, ident, now_season):
    """Positions better (+) or worse (-) than usual at this circuit, recency weighted and shrunk toward 0."""
    num = den = 0.0
    n = 0
    seen = []
    for r in hist:
        if r["circuit"] != circuit or r["dns"]:
            continue
        if (r["driver"] if kind == "d" else r["team"]) != ident:
            continue
        base = means.get((kind, r["season"], ident))
        if not base or base[0] is None:
            continue
        w = 0.82 ** (now_season - r["season"])
        resid = base[0] - r["grid"] if r["grid"] else 0.0
        if not r["dnf"] and r["pos"] and base[1]:
            resid = 0.5 * resid + 0.5 * (base[1] - r["pos"])
        num += w * resid; den += w; n += 1
        seen.append({"season": r["season"], "grid": r["grid"], "pos": None if r["dnf"] else r["pos"], "dnf": r["dnf"],
                     "team": r["team"]})
    k = 3.0 if kind == "d" else 4.0
    adj = num / (den + k) if den else 0.0
    return max(-3.0, min(3.0, adj)), n, sorted(seen, key=lambda s: -s["season"])


# ------------------------------------------------------------------ this season
def _season_form(year=SEASON, cutoff=None):
    """Recency-weighted qualifying/race/sprint pace per driver code this season (rounds before `cutoff` only)."""
    keep = (lambda r: int(r["round"]) < cutoff) if cutoff else (lambda r: True)
    quali = [r for r in data.results(year, "qualifying") if keep(r)]
    races = [r for r in data.results(year) if keep(r)]
    sprints = [r for r in data.results(year, "sprint") if keep(r)]
    last_round = max([int(r["round"]) for r in races] + [0])
    qd, rd, sd = defaultdict(list), defaultdict(list), defaultdict(list)
    team_of, team_starts, team_dnfs, driver_dnf = {}, defaultdict(float), defaultdict(float), defaultdict(list)
    for r in quali:
        rnd = int(r["round"])
        for x in r["QualifyingResults"]:
            qd[x["Driver"]["code"]].append((rnd, int(x["position"])))
    for r in races:
        rnd, cid = int(r["round"]), r["Circuit"]["circuitId"]
        for x in r["Results"]:
            code, tid = x["Driver"]["code"], x["Constructor"]["constructorId"]
            team_of[code] = tid
            if x.get("status") == "Did not start":
                continue
            team_starts[tid] += 0.9 ** (last_round - rnd)
            dnf = _dnf(x)
            team_dnfs[tid] += dnf * 0.9 ** (last_round - rnd)
            driver_dnf[code].append(dnf)
            grid = _num(x.get("grid")) or 22
            if not dnf:
                rd[code].append((rnd, int(x["position"]), grid, cid))
    for r in sprints:
        rnd = int(r["round"])
        for x in r["SprintResults"]:
            if not _dnf(x):
                sd[x["Driver"]["code"]].append((rnd, int(x["position"]), _num(x.get("grid")) or 22))
    return {"quali": qd, "race": rd, "sprint": sd, "team_of": team_of, "team_starts": team_starts,
            "team_dnfs": team_dnfs, "last_round": last_round, "n_quali": len(quali), "driver_dnf": driver_dnf,
            "race_rows": races}


def _wmean(pairs, last, half=0.88):
    """Recency-weighted mean of (round, value) pairs."""
    if not pairs:
        return None, 0.0
    w = np.array([half ** (last - p[0]) for p in pairs])
    v = np.array([p[1] for p in pairs], float)
    return float((w * v).sum() / w.sum()), float(w.sum())


def _fantasy_history(upto):
    """Per-gameday fantasy points for every player (gameday 1..upto)."""
    out = {}
    for gd in range(1, upto + 1):
        try:
            out[gd] = {p["PlayerId"]: p for p in data.players(gd)}
        except Exception:
            pass
    return out


def _track_svgs():
    """Track outlines (bacinger/f1-circuits GeoJSON) projected to a 100x100 SVG path per circuit."""
    import os
    import json
    import requests
    p = data._cache("tracks")
    if os.path.exists(p):
        return data._read(p)
    try:
        gj = requests.get("https://raw.githubusercontent.com/bacinger/f1-circuits/master/f1-circuits.geojson",
                          timeout=40).json()
    except Exception:
        return {}
    out = {}
    for f in gj["features"]:
        pts = f["geometry"]["coordinates"]
        if f["geometry"]["type"] == "MultiLineString":
            pts = pts[0]
        lat0 = math.radians(sum(c[1] for c in pts) / len(pts))
        xs = [c[0] * math.cos(lat0) for c in pts]
        ys = [-c[1] for c in pts]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        s = 90 / max(x1 - x0, y1 - y0)
        ox, oy = (100 - (x1 - x0) * s) / 2, (100 - (y1 - y0) * s) / 2
        d = "M" + " L".join(f"{(x - x0) * s + ox:.1f},{(y - y0) * s + oy:.1f}" for x, y in zip(xs, ys)) + " Z"
        out[f["properties"]["id"]] = {"path": d, "name": f["properties"]["Name"], "length": f["properties"].get("length")}
    data._write(p, out)
    return out


# ------------------------------------------------------------------ the simulator
def _ranks(latent):
    """Row-wise ranks (1 = smallest latent)."""
    return latent.argsort(axis=1).argsort(axis=1) + 1


def simulate_weekend(drv, prof, sprint, rng, n=N_SIMS, fixed_grid=None):
    """drv: list of dicts with q_mean, r_mean, adj, p_dnf, ot, team.  Returns per-sim points arrays."""
    D = len(drv)
    q_mean = np.array([d["q_mean"] - d["adj"] for d in drv])
    delta = np.array([d["delta"] for d in drv])
    sq = np.array([d["q_sd"] for d in drv])
    p_dnf = np.array([d["p_dnf"] for d in drv])
    ot = np.array([d["ot"] for d in drv])
    beta = prof["beta"]
    out = {}

    def session(kind, beta_s, dnf_scale, pts_table, ot_scale):
        ql = q_mean + sq * rng.standard_normal((n, D))
        grid = _ranks(ql).astype(float)
        if fixed_grid is not None:
            i, g = fixed_grid
            # put driver i on slot g and slide the others to make room
            others = np.delete(np.arange(D), i)
            o_rank = _ranks(np.delete(ql, i, axis=1)).astype(float)
            grid[:, others] = o_rank + (o_rank >= g)
            grid[:, i] = g
        lat = beta_s * grid + (1 - beta_s) * q_mean + delta + prof["race_sd"] * rng.standard_normal((n, D))
        dnf = rng.random((n, D)) < p_dnf * dnf_scale
        lat = np.where(dnf, 1e6 + lat, lat)
        fin = _ranks(lat).astype(float)
        table = np.zeros(D + 1)
        table[1:len(pts_table) + 1] = pts_table
        pos_pts = table[np.minimum(fin, D).astype(int)]
        gained = grid - fin
        overt = ot * ot_scale * (1 + 0.15 * np.clip(gained, 0, None)) / 1.3
        pts = np.where(dnf, DNF_PTS, pos_pts + gained + overt)
        # fastest lap: usually one of the quick cars that finished
        fl_w = np.where(dnf, 0, np.exp(-fin / 3.0))
        fl = (fl_w / fl_w.sum(axis=1, keepdims=True)).cumsum(axis=1)
        pick = (rng.random((n, 1)) < fl).argmax(axis=1)
        pts[np.arange(n), pick] += FASTEST_LAP[kind]
        return grid, fin, dnf, pts, ql

    # qualifying (and the race grid)
    grid, fin, dnf, rpts, ql = session("race", beta, 1.0, RACE_PTS, 1.0)
    qpos = grid
    qtable = np.zeros(D + 1)
    qtable[1:11] = QUALI_PTS
    qpts = qtable[qpos.astype(int)]
    # driver of the day: biggest charge through the field (plus a popularity coin-flip)
    dscore = np.where(dnf, -99, (grid - fin) + 2.5 * rng.standard_normal((n, D)))
    dotd = dscore.argmax(axis=1)
    rpts[np.arange(n), dotd] += DOTD
    out.update(qpos=qpos, qpts=qpts, grid=grid, fin=fin, dnf=dnf, rpts=rpts, dotd=dotd)
    if sprint:
        sg, sf, sdnf, spts, _ = session("sprint", min(0.95, beta + 0.12), 0.35, SPRINT_PTS, 0.45)
        out.update(sgrid=sg, sfin=sf, sdnf=sdnf, spts=spts)
    else:
        out["spts"] = np.zeros_like(rpts)
    return out


def _constructor_points(sim, teams, team_idx):
    """Constructor = both drivers' points (minus driver of the day) + qualifying progression bonus."""
    n = sim["qpts"].shape[0]
    res = {}
    for t in teams:
        idx = team_idx[t]
        if not idx:
            res[t] = np.zeros(n)
            continue
        dotd_mask = np.zeros((n, len(idx)))
        for j, i in enumerate(idx):
            dotd_mask[:, j] = (sim["dotd"] == i) * DOTD
        drv = (sim["qpts"][:, idx] + sim["rpts"][:, idx] + sim["spts"][:, idx] - dotd_mask).sum(axis=1)
        q = sim["qpos"][:, idx]
        q2 = (q <= 16).sum(axis=1)
        q3 = (q <= 10).sum(axis=1)
        bonus = np.select([q3 == 2, q3 == 1, q2 == 2, q2 == 1], [10, 5, 3, 1], -1)
        res[t] = drv + bonus
    return res


# ------------------------------------------------------------------ build
def build(horizon=None, seed=7, cutoff=None):
    """cutoff=R rebuilds the model as it stood before round R (back-testing): only earlier results are used."""
    now = datetime.now(timezone.utc)
    cons = data.constraints()
    cur_gd = int(cons.get("GamedayId") or 1)
    sched = data.schedule()
    jsched = {int(r["round"]): r for r in data.season_schedule(SEASON)}
    hist = [r for r in _history() if not (cutoff and r["season"] == SEASON and r["round"] >= cutoff)]
    profiles = _circuit_profiles(hist)
    means = _season_means(hist)
    form = _season_form(cutoff=cutoff)
    last = form["last_round"]
    tracks = _track_svgs()

    # ---- gamedays: sessions, deadline, lock state
    gds = defaultdict(lambda: {"sessions": []})
    for s in sched:
        g = gds[int(s["GamedayId"])]
        g.update(gameday=int(s["GamedayId"]), round=int(s["MeetingNumber"]), name=s["MeetingName"],
                 location=s.get("CircuitLocation") or s.get("MeetingLocation"), country=s.get("CountryName"),
                 official=s.get("MeetingOfficialName"), circuit_name=s.get("CircuitOfficialName"))
        g["locked"] = g.get("locked", False) or bool(s.get("GDIsLocked"))
        g["sessions"].append({"type": s["SessionType"], "start": s["SessionStartDateISO8601"]})
    podiums = {}
    for r in form["race_rows"]:
        top = sorted((x for x in r["Results"] if _num(x.get("position")) and int(x["position"]) <= 3), key=lambda x: int(x["position"]))
        podiums[int(r["round"])] = [{"code": x["Driver"]["code"], "name": x["Driver"]["familyName"],
                                     "team": x["Constructor"]["constructorId"]} for x in top]
    races = []
    for gd in sorted(gds):
        g = gds[gd]
        j = jsched.get(g["round"], {})
        cid = j.get("Circuit", {}).get("circuitId")
        country = j.get("Circuit", {}).get("Location", {}).get("country") or g["country"]
        sprint = any(s["type"].startswith("Sprint") for s in g["sessions"]) or "Sprint" in j
        first = min(s["start"] for s in g["sessions"])
        tm = tracks.get(TRACK_MAP.get(cid, ""), {})
        races.append({**g, "circuit": cid, "circuit_label": j.get("Circuit", {}).get("circuitName") or g.get("circuit_name"),
                      "locality": j.get("Circuit", {}).get("Location", {}).get("locality"), "country": country,
                      "iso": COUNTRY_ISO.get(country, ""), "sprint": sprint, "deadline": first,
                      "date": j.get("date"), "done": g["round"] <= last, "type": CIRCUIT_TYPE.get(cid, "flowing"),
                      "track": tm.get("path"), "track_km": round(tm["length"] / 1000, 3) if tm.get("length") else None,
                      "profile": _profile_public(profiles.get(cid), profiles["_global"]),
                      "podium": podiums.get(g["round"])})
    upcoming = [r for r in races if not r["locked"] and not r["done"]]
    if cutoff:
        upcoming = [r for r in races if r["round"] == cutoff]
    if horizon:
        upcoming = upcoming[:horizon]

    # ---- fantasy players and their season record
    fplayers = [p for p in data.players(cutoff or cur_gd) if p.get("IsActive") in (1, "1", True)]
    fh = _fantasy_history(last)
    # season totals and stats as they stood after the last completed race
    rec = {pid: fh[last][pid] for pid in fh.get(last, {})} if last in fh else {}
    for p in fplayers:
        r = rec.get(p["PlayerId"])
        # season points = sum of per-race points (the feed's running totals are always "as of today")
        p["_pts"] = sum(float(fh[g][p["PlayerId"]].get("GamedayPoints") or 0) for g in fh if p["PlayerId"] in fh[g])
        p["_stats"] = (r or (p if not cutoff else {})).get("AdditionalStats") or {}
    drivers = [p for p in fplayers if int(p["Skill"]) == 1]
    constructors = [p for p in fplayers if int(p["Skill"]) == 2]
    team_of_code = form["team_of"]
    fteam_to_ctor = {}
    for p in drivers:
        t = team_of_code.get(p["DriverTLA"])
        if t:
            fteam_to_ctor.setdefault(p["TeamName"], defaultdict(int))[t] += 1
    fteam_to_ctor = {k: max(v, key=v.get) for k, v in fteam_to_ctor.items()}
    for k, v in TEAM_IDS.items():
        fteam_to_ctor.setdefault(k, v)
    ctor_by_fid = {int(p["TeamId"]): fteam_to_ctor.get(p["DisplayName"].strip() or p["FUllName"].strip(),
                                                       TEAM_IDS.get(p["DisplayName"].strip()))
                   for p in constructors}
    for p in constructors:
        if not ctor_by_fid.get(int(p["TeamId"])):
            ctor_by_fid[int(p["TeamId"])] = next((fteam_to_ctor[d["TeamName"]] for d in drivers
                                                  if int(d["TeamId"]) == int(p["TeamId"]) and d["TeamName"] in fteam_to_ctor), None)

    # ---- driver pace this season (shrunk to their team-mate / field)
    field_q = np.mean([v for lst in form["quali"].values() for _, v in lst]) if form["quali"] else 11.5
    qm, rm, sm = {}, {}, {}
    for p in drivers:
        c = p["DriverTLA"]
        qm[c] = _wmean(form["quali"].get(c, []), last)
        rm[c] = _wmean([(r[0], r[1]) for r in form["race"].get(c, [])], last)
        sm[c] = _wmean([(r[0], r[1]) for r in form["sprint"].get(c, [])], last)
    team_q = defaultdict(list)
    for p in drivers:
        if qm[p["DriverTLA"]][0] is not None:
            team_q[int(p["TeamId"])].append(qm[p["DriverTLA"]][0])
    # scatter: how far qualifying results land from each driver's own average
    resid = []
    for c, lst in form["quali"].items():
        if len(lst) >= 4:
            m = np.mean([v for _, v in lst])
            resid += [v - m for _, v in lst]
    # robust spread (median absolute deviation): one qualifying crash shouldn't make everyone look random
    q_sd = float(1.4826 * np.median(np.abs(resid))) if resid else 2.5

    # constructor extras (pit stops etc.): actual constructor points minus what its drivers explain
    races_done = max(1, len([g for g in fh if g <= last]))
    # (constructor points - both drivers - qualifying bonus), race by race, recency weighted
    qrows = {int(r["round"]): r for r in data.results(SEASON, "qualifying")}
    ctor_extra = {}
    for p in constructors:
        tid = int(p["TeamId"])
        ctor = ctor_by_fid.get(tid)
        vals = []
        for g, rows in fh.items():
            c = rows.get(p["PlayerId"])
            mates = [x for x in rows.values() if str(x.get("Skill")) == "1" and int(x["TeamId"]) == tid and x.get("IsActive") in (1, "1", True)]
            if c is None or not mates:
                continue
            qr = [x for x in qrows.get(g, {}).get("QualifyingResults", []) if x["Constructor"]["constructorId"] == ctor]
            q2 = sum(int(x["position"]) <= 16 for x in qr)
            q3 = sum(int(x["position"]) <= 10 for x in qr)
            bonus = 10 if q3 == 2 else 5 if q3 == 1 else 3 if q2 == 2 else 1 if q2 == 1 else -1
            vals.append((g, float(c.get("GamedayPoints") or 0) - sum(float(x.get("GamedayPoints") or 0) for x in mates) - bonus))
        ctor_extra[tid] = _wmean(vals, last, 0.92)[0] if vals else None
    known = [v for v in ctor_extra.values() if v is not None]
    for k, v in list(ctor_extra.items()):
        if v is None:
            ctor_extra[k] = float(np.mean(known)) if known else 0.0
    mean_extra = float(np.mean(list(ctor_extra.values()))) if ctor_extra else 0.0

    stats_races = len(data.results(SEASON)) if cutoff else races_done
    season_dnf = sum(form["team_dnfs"].values()) / max(1e-9, sum(form["team_starts"].values()))
    rng = np.random.default_rng(seed)
    entries = []
    for p in drivers:
        c = p["DriverTLA"]
        tid = int(p["TeamId"])
        ctor = ctor_by_fid.get(tid) or fteam_to_ctor.get(p["TeamName"])
        q, wq = qm[c]
        mate = [v for v in team_q[tid] if v != q] or [field_q]
        prior_q = float(np.mean(mate)) + 1.0  # an unknown driver starts a little behind the team-mate
        k = SHRINK_Q
        q_mean = ((q or 0) * wq + prior_q * k) / (wq + k) if q is not None else prior_q
        # race-craft: places finished ahead (-) or behind (+) of what the grid slot and qualifying pace predicted
        rc = [(rr[0], rr[1] - (0.75 * rr[2] + 0.25 * q_mean)) for rr in form["race"].get(c, [])]
        dlt, wd = _wmean(rc, last)
        delta = (dlt * wd) / (wd + SHRINK_DELTA) if dlt is not None else 0.4
        s, ws = sm[c]
        stats = p["_stats"]
        n_races = max(1, len(form["driver_dnf"].get(c, [])) or races_done)
        # the feed only has season-to-date stats, so divide by the races they cover (all completed rounds)
        ot = float(stats.get("overtaking_pts") or 0) / max(1, stats_races)
        entries.append({
            "id": int(p["PlayerId"]), "code": c, "name": p["FUllName"], "short": p["DisplayName"], "team_id": tid,
            "team": p["TeamName"], "ctor": ctor, "price": float(p["Value"]), "selected": float(p["SelectedPercentage"] or 0),
            "captained": float(p.get("CaptainSelectedPercentage") or 0), "season_pts": p["_pts"],
            "country": p.get("CountryName"), "q_mean": q_mean, "delta": delta, "q_sd": q_sd * NOISE_SCALE,
            "s_mean": s, "ot": ot, "races": n_races,
            "dnfs": int(sum(form["driver_dnf"].get(c, []))), "pts_per_race": p["_pts"] / max(1, races_done),
            "price_change": round(float(p["Value"]) - float(p.get("OldPlayerValue") or p["Value"]), 1),
        })
    # race scatter around what grid + pace + race-craft predict (robust)
    by_code = {e["code"]: e for e in entries}
    rres = [rr[1] - (0.75 * rr[2] + 0.25 * by_code[c]["q_mean"] + by_code[c]["delta"])
            for c, lst in form["race"].items() if c in by_code for rr in lst]
    race_sd = NOISE_SCALE * (float(1.4826 * np.median(np.abs(rres))) if rres else 2.5)
    # driver id per Ergast (for circuit history)
    code_to_did = {}
    for r in form["race_rows"]:
        for x in r["Results"]:
            code_to_did[x["Driver"]["code"]] = x["Driver"]["driverId"]

    # team pace on each circuit type this season (new rules: the most relevant circuit signal)
    type_resid = defaultdict(lambda: defaultdict(list))
    for r in form["race_rows"]:
        typ = CIRCUIT_TYPE.get(r["Circuit"]["circuitId"], "flowing")
        for x in r["Results"]:
            t = x["Constructor"]["constructorId"]
            base = means.get(("t", SEASON, t))
            g = _num(x.get("grid"))
            if base and base[0] and g:
                type_resid[t][typ].append(base[0] - g)

    team_ids = sorted({e["team_id"] for e in entries})
    team_idx = {t: [i for i, e in enumerate(entries) if e["team_id"] == t] for t in team_ids}
    proj = {e["id"]: [] for e in entries}
    cproj = {int(p["PlayerId"]): [] for p in constructors}
    weekend_detail = []
    cache_sims = {}
    for race in upcoming:
        cid = race["circuit"]
        prof = _sim_profile(profiles.get(cid), profiles["_global"], race_sd)
        typ = race["type"]
        circuit_rate = prof["dnf"]
        drv = []
        for e in entries:
            did = code_to_did.get(e["code"])
            d_adj, d_n, d_hist = _circuit_form(hist, means, cid, "d", did, SEASON) if did else (0.0, 0, [])
            c_adj, c_n, _ = _circuit_form(hist, means, cid, "t", e["ctor"], SEASON) if e["ctor"] else (0.0, 0, [])
            tr = type_resid.get(e["ctor"], {}).get(typ, [])
            t_adj = sum(tr) / (len(tr) + 3.0) if tr else 0.0
            adj = 0.6 * d_adj + 0.25 * c_adj + 0.7 * t_adj
            ts, td = form["team_starts"].get(e["ctor"], 0.0), form["team_dnfs"].get(e["ctor"], 0.0)
            k = DNF_K
            p_dnf = (td + k * (0.5 * circuit_rate + 0.5 * season_dnf)) / (ts + k)
            drv.append({**e, "adj": adj, "p_dnf": p_dnf, "d_adj": d_adj, "c_adj": c_adj, "t_adj": t_adj, "d_n": d_n,
                        "history": d_hist[:6]})
        sim = simulate_weekend(drv, prof, race["sprint"], rng)
        cache_sims[race["gameday"]] = (drv, prof)
        ctor_pts = _constructor_points(sim, team_ids, team_idx)
        tot = sim["qpts"] + sim["rpts"] + sim["spts"]
        for i, d in enumerate(drv):
            x = tot[:, i]
            row = {
                "gameday": race["gameday"], "xp": float(x.mean()), "xp_quali": float(sim["qpts"][:, i].mean()),
                "xp_race": float(sim["rpts"][:, i].mean()), "xp_sprint": float(sim["spts"][:, i].mean()),
                "p10": float(np.percentile(x, 10)), "p90": float(np.percentile(x, 90)),
                "neg": float(np.minimum(x, 0).mean()),
                "exp_grid": float(sim["qpos"][:, i].mean()),
                "exp_finish": float(sim["fin"][:, i][~sim["dnf"][:, i]].mean()) if (~sim["dnf"][:, i]).any() else None,
                "p_pole": float((sim["qpos"][:, i] == 1).mean()), "p_win": float(((sim["fin"][:, i] == 1) & ~sim["dnf"][:, i]).mean()),
                "p_podium": float(((sim["fin"][:, i] <= 3) & ~sim["dnf"][:, i]).mean()),
                "p_points": float(((sim["fin"][:, i] <= 10) & ~sim["dnf"][:, i]).mean()),
                "p_q3": float((sim["qpos"][:, i] <= 10).mean()), "p_dnf": float(sim["dnf"][:, i].mean()),
                "adj": round(d["adj"], 2), "d_adj": round(d["d_adj"], 2), "c_adj": round(d["c_adj"], 2),
                "t_adj": round(d["t_adj"], 2), "d_n": d["d_n"], "history": d["history"],
            }
            proj[d["id"]].append(row)
        for p in constructors:
            tid = int(p["PlayerId"])
            x = ctor_pts.get(int(p["TeamId"]), np.zeros(1))
            extra = 0.6 * ctor_extra.get(int(p["TeamId"]), mean_extra) + 0.4 * mean_extra
            idx = team_idx.get(int(p["TeamId"]), [])
            cproj[tid].append({"gameday": race["gameday"], "xp": float(x.mean() + extra), "extra": round(extra, 1),
                               "p10": float(np.percentile(x, 10) + extra), "p90": float(np.percentile(x, 90) + extra),
                               "neg": float(np.minimum(x + extra, 0).mean()),
                               "p_both_q3": float(((sim["qpos"][:, idx] <= 10).sum(axis=1) == 2).mean()) if idx else 0.0,
                               "p_dnf_any": float(sim["dnf"][:, idx].any(axis=1).mean()) if idx else 0.0})
        weekend_detail.append({"gameday": race["gameday"], "beta": round(prof["beta"], 2),
                               "dnf_rate": round(prof["dnf"], 3), "race_sd": round(prof["race_sd"], 2)})

    players = []
    for e in entries:
        pr = proj[e["id"]]
        players.append({k: v for k, v in e.items() if k not in ("q_sd",)} | {
            "kind": "driver", "xp": [r["xp"] for r in pr], "proj": pr,
            "colour": TEAM_COLOURS.get(e["ctor"], "#888"), "flag": NATIONALITY_ISO.get(e["country"], COUNTRY_ISO.get(e["country"] or "", "")),
            "form": _recent(fh, e["id"]),
        })
    for p in constructors:
        tid = int(p["PlayerId"])
        ctor = ctor_by_fid.get(int(p["TeamId"]))
        pr = cproj[tid]
        players.append({
            "id": tid, "kind": "constructor", "code": p["DisplayName"].strip()[:3].upper() if p["DisplayName"].strip() else p["FUllName"][:3].upper(),
            "name": p["FUllName"].strip() or p["DisplayName"].strip(), "short": p["DisplayName"].strip() or p["FUllName"].strip(),
            "team_id": int(p["TeamId"]), "team": p["FUllName"].strip() or p["DisplayName"].strip(), "ctor": ctor,
            "price": float(p["Value"]), "selected": float(p["SelectedPercentage"] or 0), "captained": 0.0,
            "season_pts": p["_pts"], "pts_per_race": float(p["OverallPpints"] or 0) / races_done,
            "price_change": round(float(p["Value"]) - float(p.get("OldPlayerValue") or p["Value"]), 1),
            "xp": [r["xp"] for r in pr], "proj": pr, "colour": TEAM_COLOURS.get(ctor, "#888"), "form": _recent(fh, tid),
            "drivers": [e["code"] for e in entries if e["team_id"] == int(p["TeamId"])],
        })
    return {
        "season": SEASON, "built": now.isoformat(), "current_gameday": cur_gd, "last_round": last,
        "deadline": cons.get("DeadlineDate"), "races": races, "upcoming": [r["gameday"] for r in upcoming],
        "players": players, "weekends": weekend_detail, "noise": {"quali_sd": round(q_sd, 2), "race_sd": round(race_sd, 2)},
        "rules": {"budget": float(cons.get("MaxTeamValue") or 100), "drivers": 5, "constructors": 2,
                  "ft_per_race": FT_PER_RACE, "ft_max": FT_MAX, "hit": TRANSFER_HIT, "chips": CHIPS, "chip_names": CHIP_NAMES},
        "type_text": TYPE_TEXT, "_sims": cache_sims, "_profiles": profiles, "_hist": hist, "_means": means,
        "_code_to_did": code_to_did,
    }


def _recent(fh, pid):
    rows = []
    for gd in sorted(fh):
        p = fh[gd].get(pid)
        if p is not None:
            rows.append({"gameday": gd, "pts": float(p.get("GamedayPoints") or 0)})
    return rows[-6:]


def _sim_profile(p, g, race_sd):
    p = p or {"rho": g["rho"], "moves": g["moves"], "dnf": g["dnf"]}
    # map the circuit's grid->finish rank correlation onto the weight the grid gets in the race latent
    beta = float(np.clip(0.25 + 0.75 * (p["rho"] - 0.45) / 0.45, 0.25, 0.9))
    chaos = float(np.clip(p["moves"] / g["moves"], 0.7, 1.4))
    return {"beta": beta, "race_sd": race_sd * chaos, "dnf": float(p["dnf"])}


def _profile_public(p, g):
    if not p:
        return {"known": False, "grid_importance": None}
    rel = (p["rho"] - g["rho"])
    return {"known": True, "races": p["races"], "grid_importance": round(p["rho"], 2),
            "grid_vs_avg": "high" if rel > 0.04 else "low" if rel < -0.04 else "average",
            "moves": round(p["moves"], 1), "moves_avg": round(g["moves"], 1), "dnf_rate": round(p["dnf"], 3),
            "dnf_avg": round(g["dnf"], 3), "pole_win_rate": p["pole_win_rate"], "winners": p["winners"],
            "grid_curve": p["grid_curve"]}


def grid_scenarios(model, gameday, player_id, n=1500, seed=11):
    """Expected race-day points for one driver from every starting slot, with the rest of the field simulated."""
    drv, prof = model["_sims"][gameday]
    i = next(k for k, d in enumerate(drv) if d["id"] == player_id)
    rng = np.random.default_rng(seed)
    race = next(r for r in model["races"] if r["gameday"] == gameday)
    out = []
    for g in range(1, len(drv) + 1):
        sim = simulate_weekend(drv, prof, False, rng, n=n, fixed_grid=(i, g))
        fin, dnf = sim["fin"][:, i], sim["dnf"][:, i]
        ok = ~dnf
        out.append({"grid": g, "race_pts": round(float(sim["rpts"][:, i].mean()), 1),
                    "avg_finish": round(float(fin[ok].mean()), 1) if ok.any() else None,
                    "p_win": round(float(((fin == 1) & ok).mean()), 3), "p_podium": round(float(((fin <= 3) & ok).mean()), 3),
                    "p_points": round(float(((fin <= 10) & ok).mean()), 3)})
    return {"gameday": gameday, "race": race["name"], "driver": drv[i]["name"], "code": drv[i]["code"],
            "beta": round(prof["beta"], 2), "rows": out}


def circuit_view(m, circuit):
    """Everything we know about one circuit: its race profile, past winners, and each current driver's record there."""
    prof = m["_profiles"].get(circuit)
    race = next((r for r in m["races"] if r["circuit"] == circuit), None)
    drivers = []
    for p in m["players"]:
        if p["kind"] != "driver":
            continue
        did = m["_code_to_did"].get(p["code"])
        adj, n, rows = _circuit_form(m["_hist"], m["_means"], circuit, "d", did, SEASON) if did else (0.0, 0, [])
        fins = [r["pos"] for r in rows if r["pos"]]
        drivers.append({"id": p["id"], "code": p["code"], "name": p["name"], "team": p["team"], "colour": p["colour"],
                        "starts": n, "best": min(fins) if fins else None, "avg_finish": round(sum(fins) / len(fins), 1) if fins else None,
                        "wins": sum(1 for f in fins if f == 1), "podiums": sum(1 for f in fins if f <= 3),
                        "dnfs": sum(1 for r in rows if r["dnf"]), "form": round(adj, 2), "history": rows[:8]})
    teams = {}
    for p in m["players"]:
        if p["kind"] == "constructor" and p.get("ctor"):
            adj, n, rows = _circuit_form(m["_hist"], m["_means"], circuit, "t", p["ctor"], SEASON)
            teams[p["id"]] = {"name": p["name"], "colour": p["colour"], "form": round(adj, 2), "races": n}
    return {"circuit": circuit, "race": race, "profile": _profile_public(prof, m["_profiles"]["_global"]),
            "type": CIRCUIT_TYPE.get(circuit), "drivers": sorted(drivers, key=lambda d: (d["avg_finish"] is None, d["avg_finish"] or 99)),
            "teams": teams}
