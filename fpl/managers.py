"""Manager profiles: how each current PL manager's teams have played over the last ~2 seasons, and which
roles produce the attacking returns (and FPL points) under them. Most useful when a manager is new to a club.

Sources:
  * Wikipedia - current manager per club + their coaching career (clubs, start/end dates, match records)
  * Understat - per-match lineups with exact positions (DR/DL/DC/DMR/AMR/FW...) and each player's xG/xA/G/A,
                for every club in the top 5 European leagues
  * vaastav FPL archive (GitHub) - actual FPL points per player for past PL seasons

Role classification per match (starters only):
  three centre-backs (DC) => back three: wide defenders / wide midfielders are WING-BACKS
  otherwise DR/DL => FULL-BACKS, MR/ML => wide midfielders (grouped with wingers)
"""
import csv
import difflib
import io
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import data, wiki
from .names import TEAM_ALIASES, norm, player_score

US = "https://understat.com"
US_LEAGUES = ("EPL", "La_liga", "Bundesliga", "Serie_A", "Ligue_1")
LEAGUE_NAME = {"EPL": "Premier League", "La_liga": "La Liga", "Bundesliga": "Bundesliga", "Serie_A": "Serie A", "Ligue_1": "Ligue 1"}
VAASTAV = "https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/master/data/{s}/{f}"
MAX_MATCHES = 60
ROLES = ["CB", "FB", "WB", "DM", "CM", "AM", "W", "ST"]
ROLE_NAME = {"CB": "Centre-backs", "FB": "Full-backs", "WB": "Wing-backs", "DM": "Defensive mids", "CM": "Central mids",
             "AM": "No. 10s", "W": "Wingers / wide mids", "ST": "Strikers"}
FITS = {**{r: {r} for r in ROLES}, "FB": {"FB", "WB"}, "WB": {"FB", "WB"}}  # full-backs and wing-backs are interchangeable
ROLE_POS = {"CB": {2}, "FB": {2, 3}, "WB": {2, 3}, "DM": {3, 2}, "CM": {3}, "AM": {3, 4}, "W": {3, 4, 2}, "ST": {4, 3}}
H = {"X-Requested-With": "XMLHttpRequest"}
YEAR = 365 * 24 * 3600


def _us(path, key, ttl):
    try:
        return data._get(f"{US}/{path}", f"understat/{key}", ttl, headers=H)
    except Exception:
        return None


# Wikipedia's club names -> Understat's, where they share too little to match by spelling
US_NAME = {"RB Leipzig": "RasenBallsport Leipzig", "1. FC Köln": "FC Cologne", "Athletic Bilbao": "Athletic Club",
           "Borussia Mönchengladbach": "Borussia M.Gladbach", "Wolves": "Wolverhampton Wanderers", "Inter Milan": "Inter",
           "Milan": "AC Milan", "PSG": "Paris Saint Germain"}


def _match_title(name, titles):
    name = US_NAME.get(name, name)
    if name in titles:
        return name
    n = norm(name).replace(" fc", "").replace("afc ", "").strip()
    best, score = None, 0.0
    for t in titles:
        tn = norm(t)
        s = 1.0 if (tn == n or tn in n or n in tn) else difflib.SequenceMatcher(None, tn, n).ratio()
        if s > score:
            best, score = t, s
    return best if score >= 0.75 else None


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if "T" in s else \
        datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def _roles(starters):
    dc = sum(1 for p in starters if p["position"] == "DC")
    back3 = dc >= 3
    out = {}
    for p in starters:
        pos = p["position"]
        if pos == "GK":
            r = "GK"
        elif pos == "DC":
            r = "CB"
        elif pos in ("DR", "DL"):
            r = "WB" if back3 else "FB"
        elif pos in ("DMR", "DML"):
            r = "WB" if back3 else "W"
        elif pos in ("MR", "ML"):
            r = "WB" if back3 else "W"
        elif pos == "DMC":
            r = "DM"
        elif pos == "MC":
            r = "CM"
        elif pos == "AMC":
            r = "AM"
        elif pos in ("AMR", "AML", "FWR", "FWL"):
            r = "W"
        elif pos.startswith("FW"):
            r = "ST"
        else:
            r = "CM"
        out[p["player_id"]] = r
    return out, back3, dc


def _season_of(d):
    return d.year if d.month >= 7 else d.year - 1


def _vaastav(season):
    s = f"{season}-{str(season + 1)[2:]}"
    try:
        raw = data._get_text(VAASTAV.format(s=s, f="players_raw.csv"), f"vaastav/{s}_players", 30 * 24 * 3600)
        teams = data._get_text(VAASTAV.format(s=s, f="teams.csv"), f"vaastav/{s}_teams", 30 * 24 * 3600)
    except Exception:
        return None
    tmap = {r["id"]: r["name"] for r in csv.DictReader(io.StringIO(teams))}
    rows = list(csv.DictReader(io.StringIO(raw)))
    for r in rows:
        r["_team"] = tmap.get(r["team"], "")
    return rows


def build(boot, now=None, ctx=None):
    """ctx (optional, for other games such as UCL): {"clubs": {tid: Wikipedia page title}, "meta": {tid: {"name", "short_name"}},
    "current": {tid: [{"id", "web_name", "element_type", "total_points", "now_cost"}]}}."""
    now = now or datetime.now(timezone.utc)
    cur_season = _season_of(now)
    seasons = [cur_season - 2, cur_season - 1, cur_season]
    window_start = datetime(cur_season - 2, 7, 1, tzinfo=timezone.utc)

    league_titles = {}
    for s in seasons:
        for lg in US_LEAGUES:
            d = _us(f"getLeagueData/{lg}/{s}", f"league_{lg}_{s}", 6 * 3600 if s == cur_season else YEAR)
            if d:
                league_titles[(lg, s)] = [t["title"] for t in d.get("teams", {}).values()]

    # --- who manages each club, and where they were before
    if ctx:
        clubs = ctx["clubs"]
    else:
        names = {t["id"]: [t["name"], *TEAM_ALIASES.get(t["name"], [])] for t in boot["teams"]}
        clubs = wiki.season_clubs(f"{cur_season}–{(cur_season + 1) % 100:02d} Premier League", names)
    coaches = wiki.managers(clubs, now)

    plans = {}  # tid -> list of (league, season, title, start, end, team_name)
    for tid, c in coaches.items():
        stints = []
        for e in c["stints"]:
            # whole-word check, so "Sunderland" isn't mistaken for an "Under 21" side
            youth = bool(set(norm(e["team"]).split()) & {"under", "u17", "u18", "u19", "u20", "u21", "u23", "castilla", "youth",
                                                         "reserves", "academy", "ii", "b", "jong"})
            if e["end"] < window_start or youth:
                continue
            stints.append({"team": e["team"], "start": max(e["start"], window_start), "end": e["end"], "active": e["active"],
                           "since": e["start"], "record": e["record"]})
        cur = next((s for s in reversed(stints) if s["active"]), None)
        c["record"] = cur["record"] if cur else {}
        c["since"] = cur["since"].strftime("%d %b %Y") if cur else None
        c["since_dt"] = cur["since"] if cur else None
        plan = []
        for s in stints:
            for season in seasons:
                # the stint must cover 45+ days of the actual playing season (Aug-May), so a June
                # appointment isn't credited with the previous season under another manager
                lo = datetime(season, 8, 1, tzinfo=timezone.utc)
                hi = datetime(season + 1, 5, 31, tzinfo=timezone.utc)
                overlap = (min(s["end"], hi) - max(s["start"], lo)).days
                if overlap < 45 and not (s["active"] and season == cur_season and s["start"] <= now):
                    continue
                for lg in US_LEAGUES:
                    title = _match_title(s["team"], league_titles.get((lg, season), []))
                    if title:
                        plan.append((lg, season, title, s["start"], s["end"], s["team"]))
                        break
        plans[tid] = plan

    # --- team match lists, then every match's lineup (finished matches are cached for a year)
    team_keys = {(season, title) for plan in plans.values() for _, season, title, *_ in plan}
    team_data = {}
    for season, title in team_keys:
        team_data[(season, title)] = _us(f"getTeamData/{title.replace(' ', '_')}/{season}",
                                         f"team_{title.replace(' ', '_')}_{season}",
                                         6 * 3600 if season == cur_season else YEAR)
    wanted = {}  # tid -> [(match id, side, date, season, title, league)]
    for tid, plan in plans.items():
        ms = []
        for lg, season, title, st, en, team in plan:
            td = team_data.get((season, title)) or {}
            for m in td.get("dates", []):
                if not m.get("isResult"):
                    continue
                dt = _dt(m["datetime"])
                if st <= dt <= en:
                    ms.append((m["id"], m["side"], dt, season, title, lg))
        ms.sort(key=lambda x: x[2])
        wanted[tid] = ms[-MAX_MATCHES:]
    mids = {m[0] for ms in wanted.values() for m in ms}
    with ThreadPoolExecutor(8) as ex:
        md = dict(zip(mids, ex.map(lambda i: _us(f"getMatchData/{i}", f"match_{i}", YEAR), mids)))

    # --- aggregate per manager + a baseline across every analysed team-match
    base = defaultdict(lambda: {"mins": 0.0, "xg": 0.0, "xa": 0.0})
    base_share = defaultdict(float)
    base_total = 0.0
    profiles = {}
    for tid, ms in wanted.items():
        role_tot = defaultdict(lambda: {"mins": 0.0, "xg": 0.0, "xa": 0.0, "g": 0, "a": 0})
        shapes, back3_n, n = Counter(), 0, 0
        players = defaultdict(lambda: {"mins": 0.0, "xg": 0.0, "xa": 0.0, "g": 0, "a": 0, "roles": Counter(), "teams": set()})
        team_xgi = 0.0
        for mid, side, dt, season, title, lg in ms:
            m = md.get(mid)
            if not m:
                continue
            ro = list((m.get("rosters") or {}).get(side, {}).values())
            starters = [p for p in ro if p.get("position") and p["position"] != "Sub"]
            if len(starters) < 10:
                continue
            roles, back3, dc = _roles(starters)
            n += 1
            back3_n += back3
            wide = sum(1 for r in roles.values() if r in ("FB", "WB"))
            shapes[f"{'3' if back3 else '4' if dc == 2 else str(dc)} at the back" + (" + wing-backs" if back3 and wide else "")] += 1
            for p in ro:
                mins = float(p.get("time") or 0)
                if mins <= 0:
                    continue
                r = roles.get(p["player_id"])  # None = substitute (Understat gives no slot for subs)
                if r == "GK":
                    continue
                xg, xa = float(p.get("xG") or 0), float(p.get("xA") or 0)
                g, a = int(p.get("goals") or 0), int(p.get("assists") or 0)
                team_xgi += xg + xa
                if r:
                    rt = role_tot[r]
                    rt["mins"] += mins; rt["xg"] += xg; rt["xa"] += xa; rt["g"] += g; rt["a"] += a
                    b = base[r]; b["mins"] += mins; b["xg"] += xg; b["xa"] += xa
                    base_share[r] += xg + xa
                    base_total += xg + xa
                pl = players[(p["player_id"], p["player"])]
                pl["mins"] += mins; pl["xg"] += xg; pl["xa"] += xa; pl["g"] += g; pl["a"] += a
                if r:
                    pl["roles"][r] += mins
                pl["teams"].add(f"{title} {str(season)[2:]}/{str(season + 1)[2:]}")
        profiles[tid] = {"n": n, "back3": back3_n, "shapes": shapes, "roles": role_tot, "players": players,
                         "team_xgi": team_xgi}

    base_rate = {r: ((v["xg"] + v["xa"]) / v["mins"] * 90 if v["mins"] else 0) for r, v in base.items()}
    base_sh = {r: (base_share[r] / base_total if base_total else 0) for r in ROLES}

    # --- FPL points from past PL seasons (actual) for each manager's PL stints
    va = {s: _vaastav(s) for s in seasons if s < cur_season}
    teams_by_id = ctx["meta"] if ctx else {t["id"]: t for t in boot["teams"]}
    out = []
    for tid, c in coaches.items():
        pr = profiles.get(tid, {"n": 0})
        team = teams_by_id[tid]
        roles = []
        for r in ROLES:
            v = pr.get("roles", {}).get(r)
            if not v or v["mins"] < 270:
                continue
            rate = (v["xg"] + v["xa"]) / v["mins"] * 90
            share = (v["xg"] + v["xa"]) / pr["team_xgi"] if pr["team_xgi"] else 0
            roles.append({"role": r, "name": ROLE_NAME[r], "mins": round(v["mins"]), "xgi90": round(rate, 3),
                          "base_xgi90": round(base_rate.get(r, 0), 3),
                          "index": round(rate / base_rate[r], 2) if base_rate.get(r) else None,
                          "share": round(share, 3), "base_share": round(base_sh.get(r, 0), 3),
                          "goals": v["g"], "assists": v["a"]})
        top = sorted(pr.get("players", {}).items(), key=lambda kv: -(kv[1]["xg"] + kv[1]["xa"]))[:10]
        top_players = [{"name": k[1], "role": v["roles"].most_common(1)[0][0] if v["roles"] else "Sub", "mins": round(v["mins"]),
                        "goals": v["g"], "assists": v["a"], "xg": round(v["xg"], 1), "xa": round(v["xa"], 1),
                        "xgi90": round((v["xg"] + v["xa"]) / v["mins"] * 90, 2) if v["mins"] >= 270 else None,
                        "teams": sorted(v["teams"])} for k, v in top]

        # actual FPL points by position for PL stints (season totals for the club that season)
        fpl_seasons = []
        for lg, season, title, st, en, tname in plans.get(tid, []):
            if lg != "EPL" or season not in va or not va[season]:
                continue
            # element_type 5 = the 2024/25 "assistant manager" chip entries, not players
            rows = [r for r in va[season] if r.get("element_type") in ("1", "2", "3", "4")
                    and (_match_title(r["_team"], [title]) or _match_title(title, [r["_team"]]))]
            if not rows:
                continue
            by_pos = defaultdict(int)
            for r in rows:
                by_pos[{"1": "GKP", "2": "DEF", "3": "MID", "4": "FWD"}[r["element_type"]]] += int(r["total_points"] or 0)
            tot = sum(by_pos.values()) or 1
            best = sorted(rows, key=lambda r: -int(r["total_points"] or 0))[:5]
            fpl_seasons.append({"season": f"{season}/{str(season + 1)[2:]}", "team": title,
                                "partial": (en - st).days < 300,
                                "share": {k: round(v / tot, 3) for k, v in by_pos.items()},
                                "top": [{"name": r["web_name"], "pos": {"1": "GKP", "2": "DEF", "3": "MID", "4": "FWD"}[r["element_type"]],
                                         "points": int(r["total_points"] or 0)} for r in best]})

        # this season at the current club, from live FPL data
        cur_rows = ctx["current"].get(tid, []) if ctx else [e for e in boot["elements"] if e["team"] == tid]
        cur_pts = defaultdict(int)
        for e in cur_rows:
            cur_pts[{1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}[e["element_type"]]] += e["total_points"]
        ct = sum(cur_pts.values()) or 1

        # the role each current player filled most in this manager's line-ups
        lineup = [(k[1], v["roles"].most_common(1)[0][0]) for k, v in pr.get("players", {}).items() if v["roles"]]
        role_of = {}
        for e in cur_rows:
            el = {"first_name": e.get("first_name", ""), "second_name": e.get("second_name", e["web_name"]), "web_name": e["web_name"]}
            s, r = max(((player_score(el, n), r) for n, r in lineup), default=(0, None))
            if s >= 0.85 and e["element_type"] in ROLE_POS[r]:
                role_of[e["id"]] = r

        # who in the current squad plays the roles this manager's teams get most out of
        fits = []
        good = [r for r in roles if r["index"] and r["index"] >= 1.15 and r["mins"] >= 900]
        for r in sorted(good, key=lambda x: -x["index"]):
            names = [{"id": e["id"], "name": e["web_name"], "pos": role_of[e["id"]], "price": e["now_cost"] / 10}
                     for e in sorted(cur_rows, key=lambda e: -e["total_points"]) if role_of.get(e["id"]) in FITS[r["role"]]]
            if names:
                fits.append({"role": r["role"], "name": r["name"], "index": r["index"], "players": names[:6]})

        since = c.get("since_dt")
        cur_matches = sum(1 for mid, side, dt, season, title, lg in wanted.get(tid, []) if since and dt >= since and lg == "EPL")
        out.append({
            "team_id": tid, "team": team["name"], "short": team["short_name"],
            "manager": c["name"], "since": c.get("since"), "record": c.get("record"),
            "new": since is not None and (now - since).days < 180,
            "pl_matches_in_charge": cur_matches,
            "stints": [x for x in ({"team": tname, "league": LEAGUE_NAME[lg], "season": f"{season}/{str(season + 1)[2:]}",
                                    "matches": sum(1 for w in wanted.get(tid, []) if w[3] == season and w[4] == title)}
                                   for lg, season, title, st, en, tname in plans.get(tid, [])) if x["matches"]],
            "matches_analysed": pr.get("n", 0),
            "back3_share": round(pr["back3"] / pr["n"], 3) if pr.get("n") else None,
            "shapes": [{"shape": k, "share": round(v / pr["n"], 3)} for k, v in pr["shapes"].most_common(4)] if pr.get("n") else [],
            "roles": roles, "top_players": top_players, "fpl_seasons": fpl_seasons,
            "current_fpl_share": {k: round(v / ct, 3) for k, v in cur_pts.items()},
            "system_fits": fits,
        })
    # league-wide FPL points share by position (average club, past PL seasons) for comparison
    pos_tot, all_tot = defaultdict(int), 0
    for rows in va.values():
        for r in rows or []:
            if r.get("element_type") in ("1", "2", "3", "4"):
                pts = int(r["total_points"] or 0)
                pos_tot[{"1": "GKP", "2": "DEF", "3": "MID", "4": "FWD"}[r["element_type"]]] += pts
                all_tot += pts
    fpl_base = {k: round(v / all_tot, 3) for k, v in pos_tot.items()} if all_tot else {}

    out.sort(key=lambda x: x["team"])
    return {"managers": out, "baseline": {"xgi90": {r: round(v, 3) for r, v in base_rate.items()},
                                          "share": {r: round(v, 3) for r, v in base_sh.items()}},
            "fpl_baseline": fpl_base, "matches": sum(1 for m in md.values() if m),
            "latest_match": max((x[2] for ms in wanted.values() for x in ms if md.get(x[0])), default=now).strftime("%d %b %Y")}
