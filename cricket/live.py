"""Live cricket: poll ESPN for matches in scope, keep scorecards, predict automatically, learn from results.

Every POLL seconds:
  * upcoming matches get a pre-match prediction (refreshed until the toss / first ball),
  * live matches: the scorecard is parsed into a match state; when it changes, an in-play prediction is made and
    both are saved (table `live`),
  * finished matches are settled once: result stored, team ratings updated straight away, the match and its
    over-by-over states saved into the training tables (so the next retrain learns from it), predictions scored.
Scope: men's and women's internationals (Test/ODI/T20I) and the main T20 franchise leagues.
"""
import difflib
import json
import os
import threading
import time
from datetime import datetime, timezone

import requests

from . import db, logos, model, predict

API = "https://site.web.api.espn.com/apis/site/v2/sports/cricket"
UA = {"User-Agent": "Mozilla/5.0 (XPERT cricket)"}
POLL = 60
LEAGUES = {"IPL": "Indian Premier League", "BBL": "Big Bash League", "PSL": "Pakistan Super League",
           "CPL": "Caribbean Premier League", "SA20": "SA20", "ILT20": "International League T20",
           "MLC": "Major League Cricket", "BPL": "Bangladesh Premier League"}
INTL_MEN = {"1": "Test", "2": "ODI", "3": "T20"}
# ESPN league ids of the competitions followed even between seasons (franchise leagues + men's ICC events)
FOLLOWED = {8048: "IPL", 8044: "BBL", 8679: "PSL", 8623: "CPL", 21275: "SA20", 20921: "ILT20", 21266: "MLC", 8653: "BPL",
            8604: "T20 World Cup", 8037: "Champions Trophy"}
UPCOMING_DAYS = 14
_mem = {"panel": None, "panel_t": 0, "summaries": {}, "lock": threading.Lock(), "last_poll": None, "error": None}


def _get(url, timeout=20):
    r = requests.get(url, headers=UA, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _national_teams():
    t = _mem.get("nat")
    if t is None or time.time() - _mem.get("nat_t", 0) > 6 * 3600:
        rows = db.conn().execute("SELECT team1, team2 FROM matches WHERE team_type='international'").fetchall()
        t = {x for r in rows for x in r}
        _mem["nat"], _mem["nat_t"] = t, time.time()
    return t


def fmt_of(cls):
    card = (cls or {}).get("generalClassCard") or (cls or {}).get("eventType") or ""
    if "Test" in card:
        return "Test"
    if "ODI" in card or "One-Day" in card or "One Day" in card:
        return "ODI"
    if "T20" in card or "Twenty20" in card:
        return "T20"
    return None


def truthy(x):
    """ESPN sends booleans as text ("true"/"false") in places; the text "false" must not count as true."""
    return x is True or (isinstance(x, str) and x.lower() == "true")


def league_label(league):
    abbr, name = league.get("abbreviation") or "", league.get("name") or ""
    if "women" in name.lower() or abbr.startswith("W"):
        return None
    for k, v in LEAGUES.items():
        if abbr == k or name == v or name.startswith(v):
            return k
    return None


def in_scope(league, ev):
    """Men's internationals (Test/ODI/T20I) or a main men's franchise league."""
    comp = ev["competitions"][0]
    cls = comp.get("class") or {}
    teams = [c["team"]["displayName"] for c in comp.get("competitors", [])]
    if any("women" in t.lower() for t in teams):
        return False
    return bool(league_label(league)) or str(cls.get("internationalClassId")) in INTL_MEN


def _logo(team):
    """ESPN team logo (key 'logo', older payloads 'logos'); remembered for tables that need it later."""
    url = team.get("logo") or (team.get("logos") or [{}])[0].get("href")
    name = team.get("displayName")
    if url:
        logos.remember(predict.team_name(name), url)
        logos.remember(name, url)
    return url or logos.get(predict.team_name(name))


def panel():
    """All matches ESPN lists right now (cached 45s)."""
    if _mem["panel"] is not None and time.time() - _mem["panel_t"] < 45:
        return _mem["panel"]
    if _mem.get("panel_lock"):
        return _mem["panel"] or []
    _mem["panel_lock"] = True
    try:
        return _panel()
    finally:
        _mem["panel_lock"] = False


def _panel():
    j = _get(f"{API}/scorepanel")
    out = []
    for sc in j.get("scores", []):
        lg = (sc.get("leagues") or [{}])[0]
        for ev in sc.get("events", []):
            if not in_scope(lg, ev):
                continue
            comp = ev["competitions"][0]
            out.append({"event_id": ev["id"], "league_id": lg.get("id"), "league": lg.get("name"),
                        "league_short": league_label(lg) or lg.get("abbreviation"), "name": ev.get("name"),
                        "fmt": fmt_of(comp.get("class")), "state": ev["status"]["type"]["state"],
                        "status": ev["status"]["type"].get("detail") or ev["status"]["type"].get("description"),
                        "summary": (ev.get("status") or {}).get("summary") or comp.get("status", {}).get("summary"),
                        "date": ev.get("date"), "description": comp.get("description"),
                        "teams": [{"name": c["team"]["displayName"], "abbr": c["team"].get("abbreviation"),
                                   "score": c.get("score"), "winner": truthy(c.get("winner")) if ev["status"]["type"]["state"] == "post" else None,
                                   "logo": _logo(c["team"])} for c in comp.get("competitors", [])]})
    # plus the next fortnight of every followed league (the live panel only covers the next day or two)
    seen = {m["event_id"] for m in out}
    try:
        from . import tournament
        from datetime import datetime as _dt, timedelta as _td, timezone as _tz
        horizon = _dt.now(_tz.utc) + _td(days=UPCOMING_DAYS)
        for lid, short in FOLLOWED.items():
            try:
                fx = tournament.fixtures(str(lid))
            except Exception:
                continue
            lg = fx["league"]
            for f in fx["fixtures"]:
                if f["id"] in seen or f["state"] != "pre" or not f["date"] or not f["fmt"]:
                    continue
                when = _dt.fromisoformat(f["date"].replace("Z", "+00:00"))
                if when > horizon or when < _dt.now(_tz.utc) - _td(hours=12):
                    continue
                if any("women" in t.lower() for t in f["teams"]):
                    continue
                seen.add(f["id"])
                out.append({"event_id": f["id"], "league_id": str(lid), "league": lg.get("name") or short, "league_short": short,
                            "name": f["name"], "fmt": f["fmt"], "state": "pre", "status": f["status"], "summary": f["summary"],
                            "date": f["date"], "description": f["description"], "venue": f.get("venue"),
                            "teams": [{k: t[k] for k in ("name", "abbr", "score", "winner", "logo")} for t in f["team_info"]]})
    except Exception as e:
        _mem["error"] = f"leagues: {e}"
    _mem["panel"], _mem["panel_t"] = out, time.time()
    return out


def summary(league_id, event_id, ttl=45):
    key = str(event_id)
    hit = _mem["summaries"].get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    j = _get(f"{API}/{league_id}/summary?event={event_id}")
    _mem["summaries"][key] = (time.time(), j)
    return j


def _balls(overs):
    if overs in (None, ""):
        return 0
    o = float(overs)
    whole = int(o)
    part = int(round((o - whole) * 10))
    return whole * 6 + min(part, 6)


def _xi(summ):
    """{team name: [cricsheet player ids]} from ESPN's rosters (Cricinfo ids -> Cricsheet register)."""
    out = {}
    c = db.conn()
    for ros in summ.get("rosters", []) or []:
        team = ros.get("team", {}).get("displayName")
        ids = [str(p["athlete"]["id"]) for p in ros.get("roster", []) if p.get("starter") and p.get("athlete")]
        if not ids:
            ids = [str(p["athlete"]["id"]) for p in ros.get("roster", []) if p.get("athlete")][:12]
        if not ids:
            continue
        q = ",".join("?" * len(ids))
        mapped = [r[0] for r in c.execute(f"SELECT id FROM people WHERE cricinfo IN ({q})", ids)]
        if mapped:
            out[predict.team_name(team)] = mapped
    return out


def parse(summ):
    """ESPN summary -> match state (see predict.py) + a compact scorecard for the page."""
    hd = summ.get("header", {})
    comp = (hd.get("competitions") or [{}])[0]
    fmt = fmt_of(comp.get("class"))
    comps = comp.get("competitors", [])
    if len(comps) != 2 or not fmt:
        return None
    names = {str(c["team"]["id"]): predict.team_name(c["team"]["displayName"]) for c in comps}
    disp = {str(c["team"]["id"]): c["team"]["displayName"] for c in comps}
    inns = []
    for c in comps:
        for ls in c.get("linescores", []) or []:
            if ls.get("period") is None:
                continue
            # ESPN lists every innings under both teams; the fielding side's copy has isBatting false
            if ls.get("isBatting"):
                inns.append({"period": int(ls["period"]), "team": names[str(c["team"]["id"])], "runs": int(ls.get("runs") or 0),
                             "wickets": int(ls.get("wickets") or 0), "balls": _balls(ls.get("overs")),
                             "overs": ls.get("overs"), "target": ls.get("target") or 0, "batting": bool(ls.get("isBatting")),
                             "description": ls.get("description")})
    inns.sort(key=lambda x: x["period"])
    status = comp.get("status") or {}
    st_type = status.get("type") or {}
    gender = "male"
    lg = (summ.get("meta") or {}).get("league") or {}
    league = (hd.get("league") or {})
    club = bool(league_label(league)) if league else False
    venue = ((summ.get("gameInfo") or {}).get("venue") or {}).get("fullName")
    toss = next((n.get("text") for n in summ.get("notes", []) if n.get("type") == "toss"), None)
    teams = list(names.values())
    team1 = inns[0]["team"] if inns else teams[0]
    team2 = next(t for t in teams if t != team1)
    state = None
    if inns:
        cur = inns[-1]
        bat = cur["team"]
        bowl = next(t for t in teams if t != bat)
        state = {"fmt": fmt, "gender": gender, "club": club, "team1": team1, "team2": team2, "batting": bat,
                 "bowling": bowl, "venue": venue, "innings": len(inns), "runs": cur["runs"], "wickets": cur["wickets"],
                 "balls": cur["balls"], "xi": _xi(summ)}
        if fmt != "Test" and len(inns) >= 2:
            state["target"] = cur["target"] or (inns[0]["runs"] + 1)
        if fmt == "Test":
            tot = {t: sum(i["runs"] for i in inns if i["team"] == t) for t in teams}
            state["lead"] = tot[bat] - tot[bowl]
            state["match_balls"] = sum(i["balls"] for i in inns)
    card = {"innings": inns, "status": st_type.get("detail") or st_type.get("description"), "state": st_type.get("state"),
            "summary": status.get("summary"), "toss": toss, "venue": venue, "description": hd.get("description") or comp.get("description"),
            "teams": [{"name": disp[str(c["team"]["id"])], "key": names[str(c["team"]["id"])],
                       "winner": truthy(c.get("winner")) if st_type.get("state") == "post" else None,
                       "logo": _logo(c["team"])} for c in comps],
            "matchcards": [{"innings": m.get("inningsNumber"), "team": m.get("teamName"), "kind": m.get("headline"),
                            "total": m.get("total"), "runs": m.get("runs"), "extras": m.get("extras"),
                            "players": [{k: p.get(k) for k in ("playerName", "dismissal", "runs", "ballsFaced", "fours", "sixes",
                                                               "overs", "maidens", "conceded", "wickets", "economyRate")}
                                        for p in m.get("playerDetails", [])]} for m in summ.get("matchcards", []) or []]}
    winner = next((names[str(c["team"]["id"])] for c in comps if truthy(c.get("winner"))), None) \
        if st_type.get("state") == "post" else None
    return {"fmt": fmt, "state": state, "card": card, "status_state": st_type.get("state"), "winner": winner,
            "gender": gender, "club": club, "team1": team1, "team2": team2, "venue": venue}


def _team1_prob(pred, team1):
    """In-play predictions are from the batting side's view; convert to P(team1 wins), P(draw)."""
    if not pred:
        return None, None
    p = pred["batting_win"] if pred["batting"] == team1 else pred["bowling_win"]
    return p, pred.get("draw", 0.0)


def _last_live(event_id):
    return db.conn().execute("SELECT * FROM live WHERE event_id=? ORDER BY ts DESC LIMIT 1", (event_id,)).fetchone()


def poll_once():
    """One pass over every in-scope match."""
    c = db.conn()
    now = time.time()
    seen = []
    for m in panel():
        eid, state = m["event_id"], m["state"]
        seen.append(eid)
        c.execute("""INSERT INTO live_matches(event_id, league_id, fmt, name, competition, start, status, updated)
                     VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET status=excluded.status, updated=excluded.updated""",
                  (eid, m["league_id"], m["fmt"], m["name"], m["league"], m["date"], state, now))
        row = c.execute("SELECT * FROM live_matches WHERE event_id=?", (eid,)).fetchone()
        if state == "pre":
            last = _last_live(eid)
            if last and now - last["ts"] < 6 * 3600:
                continue
            try:
                p_raw = summary(m["league_id"], eid, ttl=3600)
            except Exception:
                p_raw = None
            t1 = predict.team_name(m["teams"][0]["name"]) if m["teams"] else None
            t2 = predict.team_name(m["teams"][1]["name"]) if len(m["teams"]) > 1 else None
            if not (t1 and t2 and m["fmt"]):
                continue
            xi = _xi(p_raw) if p_raw else None   # announced XIs (after the toss), else each side's last XI
            pm = predict.pre_match(t1, t2, m["fmt"], xi=xi or None, venue=m.get("venue"))
            if pm:
                c.execute("INSERT OR REPLACE INTO live(event_id, ts, fmt, innings, overs, runs, wickets, target, state, payload, prediction) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (eid, now, m["fmt"], 0, 0, 0, 0, None, "pre", json.dumps({"team1": t1, "team2": t2}),
                           json.dumps({"pre_match": pm, "team1": t1, "team2": t2})))
        elif state == "in":
            try:
                p = parse(summary(m["league_id"], eid))
            except Exception as e:
                _mem["error"] = f"{eid}: {e}"
                continue
            if not p or not p["state"]:
                continue
            s = p["state"]
            last = _last_live(eid)
            if last and last["innings"] == s["innings"] and last["runs"] == s["runs"] and last["wickets"] == s["wickets"] \
                    and _balls(last["overs"]) == s["balls"]:
                continue
            r30 = _since(eid, s["innings"], s["balls"])
            if r30:
                s["runs_last30"], s["wkts_last30"] = s["runs"] - r30[0], s["wickets"] - r30[1]
            pred = predict.in_play(s)
            t1p, dp = _team1_prob(pred, s["team1"])
            c.execute("INSERT OR REPLACE INTO live(event_id, ts, fmt, innings, overs, runs, wickets, target, state, payload, prediction) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (eid, now, p["fmt"], s["innings"], s["balls"] // 6 + (s["balls"] % 6) / 10, s["runs"], s["wickets"],
                       s.get("target"), "in", json.dumps({"team1": s["team1"], "team2": s["team2"]}),
                       json.dumps({**(pred or {}), "team1": s["team1"], "team2": s["team2"], "team1_win": t1p, "draw": dp})))
            c.execute("UPDATE live_matches SET team1=?, team2=?, venue=? WHERE event_id=?", (s["team1"], s["team2"], p["venue"], eid))
        elif state == "post" and row and not row["settled"]:
            try:
                settle(m)
            except Exception as e:
                _mem["error"] = f"settle {eid}: {e}"
    c.commit()
    _mem["last_poll"] = now
    return len(seen)


def _since(event_id, innings, balls):
    """(runs, wickets) at the snapshot closest to 5 overs ago in this innings, if we have one within an over."""
    rows = db.conn().execute("SELECT runs, wickets, overs FROM live WHERE event_id=? AND innings=? AND state='in' ORDER BY ts",
                             (event_id, innings)).fetchall()
    want = balls - 30
    if want <= 0:
        return (0, 0) if balls >= 0 else None
    best = None
    for r in rows:
        b = int(r["overs"]) * 6 + int(round((r["overs"] - int(r["overs"])) * 10))
        if abs(b - want) <= 6 and (best is None or abs(b - want) < best[0]):
            best = (abs(b - want), r["runs"], r["wickets"])
    return (best[1], best[2]) if best else None


def settle(m):
    """A finished match: store the result, update ratings now, save it for retraining."""
    c = db.conn()
    eid = m["event_id"]
    p = parse(summary(m["league_id"], eid, ttl=0))
    if not p:
        c.execute("UPDATE live_matches SET settled=1, result='unknown' WHERE event_id=?", (eid,))
        return
    card = p["card"]
    txt = (card.get("summary") or card.get("status") or "").lower()
    if p["winner"]:
        result = "win"
    elif "draw" in txt:
        result = "draw"
    elif "tie" in txt:
        result = "tie"
    else:
        result = "no result"
    t1, t2, fmt = p["team1"], p["team2"], p["fmt"]
    c.execute("UPDATE live_matches SET settled=1, winner=?, result=?, team1=?, team2=?, venue=? WHERE event_id=?",
              (p["winner"], result, t1, t2, p["venue"], eid))
    if result in ("win", "draw", "tie"):
        r1 = c.execute("SELECT rating, matches FROM ratings WHERE team=? AND fmt=?", (t1, fmt)).fetchone()
        r2 = c.execute("SELECT rating, matches FROM ratings WHERE team=? AND fmt=?", (t2, fmt)).fetchone()
        a = r1["rating"] if r1 else model.ELO_START
        b = r2["rating"] if r2 else model.ELO_START
        s1 = 1.0 if p["winner"] == t1 else 0.0 if p["winner"] == t2 else 0.5
        e1 = model._elo_expect(a, b)
        k = model.ELO_K[fmt]
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        for team, new, old in ((t1, a + k * (s1 - e1), r1), (t2, b - k * (s1 - e1), r2)):
            c.execute("INSERT OR REPLACE INTO ratings(team, fmt, rating, matches, updated) VALUES (?,?,?,?,?)",
                      (team, fmt, round(new, 1), (old["matches"] if old else 0) + 1, today))
    # keep it for the next retrain (Cricsheet's copy replaces it when that arrives)
    inns = card["innings"]
    mid = f"espn:{eid}"
    c.execute("""INSERT OR REPLACE INTO matches(id, source, fmt, gender, team_type, competition, start_date, venue, city,
                 team1, team2, toss_winner, toss_decision, winner, result, max_overs, method, first_total)
                 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (mid, "espn", fmt, p["gender"], "club" if p["club"] else "international", m.get("league"),
               (m.get("date") or "")[:10], p["venue"], None, t1, t2, None, None, p["winner"], result,
               None if fmt == "Test" else (50 if fmt == "ODI" else 20), None, inns[0]["runs"] if inns else None))
    rows = c.execute("SELECT innings, overs, runs, wickets FROM live WHERE event_id=? AND state='in' ORDER BY ts", (eid,)).fetchall()
    by_over = {}
    for r in rows:
        b = int(r["overs"]) * 6 + int(round((r["overs"] - int(r["overs"])) * 10))
        if b and b % 6 == 0:
            by_over[(r["innings"], b // 6)] = (r["runs"], r["wickets"], b)
    totals = {i + 1: x["runs"] for i, x in enumerate(inns)}
    teams_by_inn = {i + 1: x["team"] for i, x in enumerate(inns)}
    c.execute("DELETE FROM states WHERE match_id=?", (mid,))
    for (inn, ov), (runs, wk, b) in sorted(by_over.items()):
        bat = teams_by_inn.get(inn)
        if not bat:
            continue
        prev = by_over.get((inn, ov - 5))
        c.execute("""INSERT OR REPLACE INTO states(match_id, innings, over, batting, bowling, runs, wickets, balls,
                     runs_last30, wkts_last30, target, lead, match_balls, innings_total) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (mid, inn, ov, bat, t2 if bat == t1 else t1, runs, wk, b,
                   runs - prev[0] if prev else None, wk - prev[1] if prev else None,
                   (inns[0]["runs"] + 1) if (fmt != "Test" and inn == 2) else None, None, None, totals.get(inn)))
    c.commit()


# ------------------------------------------------------------------ track record of live predictions
def record():
    """Score every prediction made on settled matches: pre-match and in-play, per format and stage."""
    c = db.conn()
    rows = c.execute("""SELECT l.event_id, l.state, l.innings, l.prediction, m.fmt, m.winner, m.result, m.team1, m.team2, m.name, m.competition
                        FROM live l JOIN live_matches m ON m.event_id = l.event_id
                        WHERE m.settled=1 AND m.result IN ('win','draw')""").fetchall()
    import math
    agg = {}
    per_match = {}
    for r in rows:
        pr = json.loads(r["prediction"] or "{}")
        team1 = pr.get("team1")
        if r["state"] == "pre":
            pm = pr.get("pre_match") or {}
            p1, pd_ = pm.get("team1"), pm.get("draw", 0.0)
            stage = "pre-match"
        else:
            p1, pd_ = pr.get("team1_win"), pr.get("draw") or 0.0
            stage = "1st innings" if r["innings"] == 1 else "2nd innings" if r["innings"] == 2 else f"innings {r['innings']}"
        if p1 is None or not team1:
            continue
        p2 = max(0.0, 1 - p1 - pd_)
        actual = "draw" if r["result"] == "draw" else ("t1" if r["winner"] == team1 else "t2")
        pa = {"t1": p1, "t2": p2, "draw": pd_}[actual]
        called = max({"t1": p1, "t2": p2, "draw": pd_}.items(), key=lambda x: x[1])[0] == actual
        for key in ((r["fmt"], stage), (r["fmt"], "all"), ("all", stage), ("all", "all")):
            a = agg.setdefault(key, {"n": 0, "ll": 0.0, "hit": 0, "brier": 0.0})
            a["n"] += 1
            a["ll"] += -math.log(max(pa, 1e-6))
            a["hit"] += int(called)
            a["brier"] += (1 - pa) ** 2 + sum(v ** 2 for k, v in {"t1": p1, "t2": p2, "draw": pd_}.items() if k != actual)
        pm_ = per_match.setdefault(r["event_id"], {"name": r["name"], "competition": r["competition"], "fmt": r["fmt"],
                                                    "winner": r["winner"], "result": r["result"], "pre": None, "snapshots": 0})
        if stage == "pre-match":
            pm_["pre"] = round(p1 if actual == "t1" else p2 if actual == "t2" else pd_, 3)
        else:
            pm_["snapshots"] += 1
    table = [{"fmt": f, "stage": s, "n": a["n"], "accuracy": round(a["hit"] / a["n"], 3),
              "logloss": round(a["ll"] / a["n"], 3), "brier": round(a["brier"] / a["n"], 3)} for (f, s), a in agg.items()]
    return {"table": sorted(table, key=lambda x: (x["fmt"] != "all", x["fmt"], x["stage"])),
            "matches": len(per_match), "recent": list(per_match.values())[-20:]}


# ------------------------------------------------------------------ background worker
_started = threading.Event()


def start(retrain_every=7 * 24 * 3600):
    """Start the poller (and the weekly history refresh + retrain) once per process."""
    if _started.is_set():
        return
    _started.set()

    def retrain():
        """Refresh history + retrain in a separate low-priority process, then pick up the new models."""
        import subprocess
        import sys
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        r = subprocess.run([sys.executable, "-m", "cricket.retrain"], cwd=root, capture_output=True, text=True)
        print((r.stdout or "")[-2000:], (r.stderr or "")[-2000:], flush=True)
        predict._cache["t"] = 0

    def due():
        return not model.load() or time.time() - (db.get_meta("model_metrics") or {}).get("trained", 0) > retrain_every

    def loop():
        if due():
            try:
                retrain()
            except Exception as e:
                _mem["error"] = f"train: {e}"
                print("[cricket] training failed:", e, flush=True)
        while True:
            try:
                poll_once()
                _mem["error"] = None
            except Exception as e:
                _mem["error"] = str(e)
                print("[cricket] poll failed:", e, flush=True)
            time.sleep(POLL)

    def weekly():
        while True:
            time.sleep(3600)
            try:
                if due():
                    retrain()
            except Exception as e:
                print("[cricket] weekly retrain failed:", e, flush=True)

    threading.Thread(target=loop, daemon=True).start()
    threading.Thread(target=weekly, daemon=True).start()


def status():
    m = db.get_meta("model_metrics") or {}
    return {"last_poll": _mem["last_poll"], "error": _mem["error"], "trained": m.get("trained"),
            "matches_in_history": m.get("matches"), "model_ready": bool(model.load())}
