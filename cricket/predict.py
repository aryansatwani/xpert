"""Predictions from a match state, using the trained models - the same features as in training.

state = {
  fmt: ODI|T20|Test, gender, club (bool), team1, team2 (team1 batted first), batting, bowling, venue,
  innings, runs, wickets, balls (legal balls this innings), target (2nd innings, limited overs),
  lead / match_balls (Tests), runs_last30 / wkts_last30 (if known), xi: {team: [player ids]}
}
"""
import difflib
import time
from collections import defaultdict
from datetime import date

import numpy as np
import pandas as pd

from . import db, model

_cache = {"t": 0}


def _tables():
    """Ratings, player form, venue pars and national-team names, refreshed every 10 minutes."""
    if time.time() - _cache["t"] < 600:
        return _cache
    c = db.conn()
    _cache["elo"] = {(r["team"], r["fmt"]): r["rating"] for r in c.execute("SELECT team, fmt, rating FROM ratings")}
    _cache["form"] = {(r["player_id"], r["fmt"]): (r["bat"], r["bowl"]) for r in
                      c.execute("SELECT player_id, fmt, bat, bowl FROM player_ratings")}
    m = pd.read_sql_query("SELECT venue, fmt, gender, team_type, first_total FROM matches "
                          "WHERE first_total IS NOT NULL AND method IS NULL AND fmt != 'Test'", c)
    base = m.groupby(["fmt", "gender", "team_type"]).first_total.mean().to_dict()
    vp = m.groupby(["venue", "fmt", "gender"]).first_total.agg(["sum", "count"])
    _cache["base_par"] = base
    _cache["venue_par"] = {k: (v["sum"], v["count"]) for k, v in vp.iterrows()}
    _cache["venues"] = sorted({k[0] for k in _cache["venue_par"] if k[0]})
    _cache["teams"] = sorted({t for (t, f) in _cache["elo"]})
    vh, ch = {}, {}
    for venue, city, g, tt, h in db.get_meta("venue_home", []) or []:
        vh[(venue, g, tt)] = h
        vh.setdefault((model.ground(venue), g, tt), h)
        if isinstance(city, str) and city:
            ch.setdefault((city.lower(), g, tt), set()).add(h)
    # a city only points at a team when every ground there agrees (not Melbourne: MCG vs Docklands)
    ch = {k: next(iter(v)) for k, v in ch.items() if len(v) == 1 and None not in v}
    _cache["venue_home"], _cache["city_home"] = vh, ch
    _cache["home_venues"] = defaultdict(list)
    for (v, g, tt) in vh:
        _cache["home_venues"][(g, tt)].append(v)
    _cache["t"] = time.time()
    return _cache


def team_name(name):
    """ESPN name -> the name used in our history (exact, then close match)."""
    T = _tables()
    if not name:
        return name
    if any((name, f) in T["elo"] for f in ("ODI", "T20", "Test")):
        return name
    hit = difflib.get_close_matches(name, T["teams"], n=1, cutoff=0.85)
    return hit[0] if hit else name


def elo(team, fmt):
    return _tables()["elo"].get((team_name(team), fmt), model.ELO_START)


def venue_par(venue, fmt, gender, club):
    T = _tables()
    base = T["base_par"].get((fmt, gender, "club" if club else "international")) or (290.0 if fmt == "ODI" else 160.0)
    v = venue
    if venue and (venue, fmt, gender) not in T["venue_par"]:
        hit = difflib.get_close_matches(venue, T["venues"], n=1, cutoff=0.6)
        v = hit[0] if hit else venue
    s, n = T["venue_par"].get((v, fmt, gender), (0.0, 0))
    return (s + model.PAR_PRIOR * base) / (n + model.PAR_PRIOR)


def home_team(venue, gender="male", club=False):
    """The side that usually plays at this ground (None = neutral or unknown)."""
    if not venue:
        return None
    T = _tables()
    tt = "club" if club else "international"
    k = (venue, gender, tt)
    if k not in T["venue_home"]:
        k = (model.ground(venue), gender, tt)
    if k not in T["venue_home"]:
        hit = difflib.get_close_matches(venue, T["home_venues"][(gender, tt)], n=1, cutoff=0.75)
        if hit:
            k = (hit[0], gender, tt)
    if k in T["venue_home"]:
        return T["venue_home"][k]
    # ESPN names often end with the city: "Sheikh Zayed Stadium, Abu Dhabi"
    for part in reversed([p.strip().lower() for p in venue.split(",")]):
        h = T["city_home"].get((part, gender, tt))
        if h:
            return h
    return None


def home_side(team1, team2, venue, gender="male", club=False):
    """+1 team1 at home, -1 team2 at home, 0 neutral."""
    h = home_team(venue, gender, club)
    return 1 if h and h == team_name(team1) else -1 if h and h == team_name(team2) else 0


def xi_strength(pids, fmt):
    """Mean of the XI's top-7 batting and top-5 bowling form ratings (1.0 = average); None if no XI known."""
    if not pids:
        return None, None
    F = _tables()["form"]
    rs = [F.get((p, fmt), (1.0, 1.0)) for p in pids]
    bats = sorted((r[0] for r in rs), reverse=True)[:model.TOP_BAT]
    bowls = sorted((r[1] for r in rs), reverse=True)[:model.TOP_BOWL]
    return float(np.mean(bats)), float(np.mean(bowls))


def last_xi(team, fmt):
    xi = db.get_meta("last_xi", {})
    return xi.get(f"{team_name(team)}|{fmt}") or []


def _xi_feats(s):
    fmt = s["fmt"]
    xi = s.get("xi") or {}
    bat_team, bowl_team = s["batting"], s["bowling"]
    b = xi_strength(xi.get(bat_team) or last_xi(bat_team, fmt), fmt)
    o = xi_strength(xi.get(bowl_team) or last_xi(bowl_team, fmt), fmt)
    raw = {"bat_bat": b[0] or 1.0, "bat_bowl": b[1] or 1.0, "opp_bat": o[0] or 1.0, "opp_bowl": o[1] or 1.0}
    return {**raw, **model.xi_derived(**raw)}


def in_play(s):
    """Live prediction for a match state. Returns a dict (probabilities from the batting side's point of view
    plus per-team, projected total for a 1st innings)."""
    B = model.load()
    if not B:
        return None
    fmt = s["fmt"]
    M = B["models"].get(fmt)
    if not M:
        return None
    eb, ew = elo(s["batting"], fmt), elo(s["bowling"], fmt)
    row = {"elo_diff": eb - ew, "women": int(s.get("gender") == "female"), **_xi_feats(s),
           "home": home_side(s["batting"], s["bowling"], s.get("venue"), s.get("gender", "male"), s.get("club"))}
    out = {"fmt": fmt, "batting": s["batting"], "bowling": s["bowling"]}
    if fmt == "Test":
        mb = s.get("match_balls") or s["balls"]
        row.update({"innings": s["innings"], "runs": s["runs"], "wickets": s["wickets"], "balls": s["balls"],
                    "lead": s.get("lead") or 0, "match_balls": mb, "balls_left_match": max(0, model.TEST_BALLS - mb)})
        X = pd.DataFrame([row])[M["features"]]
        p = M["outcome"].predict_proba(X)[0]       # classes 0 lose, 1 draw, 2 win (batting side)
        out.update({"batting_win": float(p[2]), "draw": float(p[1]), "bowling_win": float(p[0])})
    else:
        max_overs = s.get("max_overs") or (50 if fmt == "ODI" else 20)
        balls = s["balls"]
        overs_done = balls / 6
        r30 = s.get("runs_last30")
        w30 = s.get("wkts_last30")
        if r30 is None:    # no over-by-over history (joined late): estimate from the innings so far
            k = min(1.0, 5 / overs_done) if overs_done else 1.0
            r30, w30 = s["runs"] * k, s["wickets"] * k
        row.update({"innings": s["innings"], "balls_left": max_overs * 6 - balls, "wickets_left": 10 - s["wickets"],
                    "runs": s["runs"], "crr": s["runs"] / max(balls, 1) * 6, "runs_last30": r30, "wkts_last30": w30,
                    "venue_par": venue_par(s.get("venue"), fmt, s.get("gender", "male"), s.get("club")),
                    "club": int(bool(s.get("club")))})
        if s["innings"] == 2 and s.get("target"):
            need = s["target"] - s["runs"]
            row.update({"runs_needed": need, "rrr": need / max(max_overs * 6 - balls, 1) * 6})
        else:
            row.update({"runs_needed": np.nan, "rrr": np.nan})
        X = pd.DataFrame([row])
        raw = M["win"].predict_proba(X[M["features"]])[0, 1]
        p = float(M["win_iso"].predict([raw])[0])
        out.update({"batting_win": p, "bowling_win": 1 - p, "venue_par": round(row["venue_par"])})
        if s["innings"] == 1:
            Xt = X[M["total_features"]]
            med = float(M["total"].predict(Xt)[0])
            lo = float(M["total_lo"].predict(Xt)[0]) - M["widen"]
            hi = float(M["total_hi"].predict(Xt)[0]) + M["widen"]
            floor = s["runs"]
            out["projected"] = {"median": round(max(med, floor)), "low": round(max(lo, floor)), "high": round(max(hi, med, floor))}
        else:
            out["required_rate"] = round(row["rrr"], 2) if row["rrr"] == row["rrr"] else None
    out["elo"] = {s["batting"]: round(eb), s["bowling"]: round(ew)}
    out["home"] = home_team(s.get("venue"), s.get("gender", "male"), s.get("club"))
    out["xi"] = {k: round(v, 3) for k, v in _xi_feats(s).items()}
    return out


def pre_match(team1, team2, fmt, gender="male", xi=None, venue=None, club=None):
    """P(team1 wins) (+ draw for Tests) before a ball is bowled. team1/team2 order doesn't matter for the answer.
    With a venue, the home side (if any) gets the home advantage the model learned."""
    B = model.load()
    if not B:
        return None
    pm = B["models"]["prematch"].get(fmt)
    if not pm:
        return None
    e1, e2 = elo(team1, fmt), elo(team2, fmt)
    xi = xi or {}
    s1 = xi_strength(xi.get(team1) or last_xi(team1, fmt), fmt)
    s2 = xi_strength(xi.get(team2) or last_xi(team2, fmt), fmt)
    b1, w1 = (s1[0] or 1.0), (s1[1] or 1.0)
    b2, w2 = (s2[0] or 1.0), (s2[1] or 1.0)
    diff = (e1 - e2) / 100
    if club is None:
        club = is_club(team1)
    hs = home_side(team1, team2, venue, gender, club)
    full = model._prematch_X(np.array([diff]), np.array([b1 - w2 - (b2 - w1)]), np.array([b1 + w1 - b2 - w2]), fmt,
                             np.array([float(hs)]))
    if pm.get("layout") != 2:
        full = np.delete(full, 3, axis=1)   # model trained before the home column existed
    P = pm["model"].predict_proba(full[:, pm["cols"]])[0]
    cl = list(pm["model"].classes_)
    home = team1 if hs == 1 else team2 if hs == -1 else None
    if fmt == "Test":
        return {"team1": float(P[cl.index(2)]), "draw": float(P[cl.index(1)]), "team2": float(P[cl.index(0)]), "home": home}
    return {"team1": float(P[cl.index(1)]), "team2": float(P[cl.index(0)]), "draw": 0.0, "home": home}


def is_club(team):
    T = _tables()
    if "club" not in T:
        T["club"] = {r[0] for r in db.conn().execute(
            "SELECT team1 FROM matches WHERE team_type='club' UNION SELECT team2 FROM matches WHERE team_type='club'")}
    return team_name(team) in T["club"]


def players(pids, fmt):
    """Form of each player in an XI: [{id, name, bat, bowl, bat_balls, bowl_balls}] (1.0 = format average)."""
    if not pids:
        return []
    q = ",".join("?" * len(pids))
    rows = {r["player_id"]: r for r in db.conn().execute(
        f"SELECT player_id, name, bat, bowl, bat_balls, bowl_balls FROM player_ratings WHERE fmt=? AND player_id IN ({q})",
        [fmt, *pids])}
    names = {}
    missing = [p for p in pids if p not in rows]
    if missing:
        names = dict(db.conn().execute(f"SELECT player_id, name FROM lineups WHERE player_id IN ({','.join('?' * len(missing))}) "
                                       "GROUP BY player_id", missing).fetchall())
    out = []
    for p in pids:
        r = rows.get(p)
        out.append({"id": p, "name": r["name"] if r else names.get(p, p), "bat": r["bat"] if r else 1.0,
                    "bowl": r["bowl"] if r else 1.0, "bat_balls": r["bat_balls"] if r else 0,
                    "bowl_balls": r["bowl_balls"] if r else 0})
    return out


def recent(team, fmt, n=6):
    """Last n results in this format, newest first: [{date, opp, won}] (won None = no result/tie/draw)."""
    t = team_name(team)
    rows = db.conn().execute("SELECT start_date, team1, team2, winner, result FROM matches WHERE fmt=? AND (team1=? OR team2=?) "
                             "ORDER BY start_date DESC LIMIT ?", (fmt, t, t, n)).fetchall()
    return [{"date": r["start_date"], "opp": r["team2"] if r["team1"] == t else r["team1"],
             "won": (r["winner"] == t) if r["result"] == "win" else None} for r in rows]


def weights(fmt):
    """The pre-match model's learned log-odds weights by factor (0 when the factor isn't in the chosen model)."""
    B = model.load()
    pm = B["models"].get("prematch", {}).get(fmt) if B else None
    if not pm or fmt == "Test":
        return None
    coef = dict(zip(pm["cols"], pm["model"].coef_[0]))
    layout2 = pm.get("layout") == 2
    return {"rating": coef.get(0, 0.0), "xi_matchup": coef.get(1, 0.0), "xi_total": coef.get(2, 0.0),
            "home": coef.get(3, 0.0) if layout2 else 0.0}
