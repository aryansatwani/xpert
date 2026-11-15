"""Tournament and series predictions for every competition in scope that's running now.

For each competition: all its fixtures come from ESPN (played and to play). Remaining matches are simulated
SIMS times with the pre-match model (team history + player form of each side's latest XI); a match in progress
uses its current live win probability; finished matches count as they happened.

* Franchise leagues: points table (2 a win, 1 no result/tie), then the league's playoff format
  (IPL style: Qualifier 1 = 1v2, Eliminator = 3v4, Qualifier 2, Final; WPL style: 2v3 then the final vs 1st).
  -> chance of the playoffs, the final and the title. Net run rate isn't available, so level points split by rating.
* Bilateral series: series win / drawn series / loss, and the most likely scoreline.
* Other multi-team events: chance of finishing 1st, top 2 and top 4 of the table.
"""
import json
import random
import time
from collections import Counter, defaultdict

from . import db, live, predict

SIMS = 5000
PLAYOFF = {}          # every league in scope uses the IPL-style top-4 playoff format
_cache = {}


def _day(league_id, day):
    """One day of a competition's fixtures, cached on disk: finished days for a month, recent/future days for 2 hours."""
    from datetime import date as _d
    from fpl import data as fdata
    today = _d.today().strftime("%Y%m%d")
    old = day < str(int(today) - 2)
    return fdata._get(f"{live.API}/{league_id}/scoreboard?dates={day}", f"cricket/sb_{league_id}_{day}",
                      30 * 24 * 3600 if old else 2 * 3600)


def fixtures(league_id):
    """Every event of a competition, deduplicated (Tests show up on each day)."""
    hit = _cache.get(("fx", league_id))
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    from fpl import data as fdata
    base = f"{live.API}/{league_id}/scoreboard"
    first = fdata._get(base, f"cricket/sb_{league_id}", 2 * 3600)
    league = (first.get("leagues") or [{}])[0]
    days = sorted({(d if isinstance(d, str) else d.get("startDate", ""))[:10].replace("-", "") for d in league.get("calendar") or []})
    events = {e["id"]: e for e in first.get("events", [])}
    for day in days:
        try:
            for e in _day(league_id, day).get("events", []):
                events[e["id"]] = e
        except Exception:
            continue
    out = []
    for e in sorted(events.values(), key=lambda e: e.get("date", "")):
        comp = e["competitions"][0]
        cs = comp.get("competitors", [])
        if len(cs) != 2:
            continue
        st = e["status"]["type"]
        detail = (st.get("detail") or "") + " " + ((e.get("status") or {}).get("summary") or "")
        state = st.get("state")
        if state == "post" and st.get("completed") is False:
            state = "pre" if "postpon" in detail.lower() else "post"
        winner = next((c["team"]["displayName"] for c in cs if live.truthy(c.get("winner"))), None) if state == "post" else None
        result = None
        if state == "post":
            dl = detail.lower()
            result = "win" if winner else "draw" if "draw" in dl else "tie" if "tie" in dl else "no result"
        cls = comp.get("class") or {}
        teams = [{"name": c["team"]["displayName"], "abbr": c["team"].get("abbreviation"), "score": c.get("score"),
                  "winner": (live.truthy(c.get("winner")) if state == "post" else None), "logo": live._logo(c["team"]),
                  "home": c.get("homeAway") == "home"} for c in cs]
        out.append({"id": e["id"], "date": e.get("date"), "state": state, "description": comp.get("description"),
                    "fmt": live.fmt_of(cls), "intl": str(cls.get("internationalClassId")) in live.INTL_MEN,
                    "summary": (e.get("status") or {}).get("summary"), "teams": [t["name"] for t in teams], "team_info": teams,
                    "venue": ((comp.get("venue") or {}).get("fullName")), "name": e.get("name"),
                    "winner": winner, "result": result, "status": st.get("detail")})
    res = {"league": league, "fixtures": out}
    _cache[("fx", league_id)] = (time.time(), res)
    return res


KO_WORDS = ("final", "qualifier", "eliminator", "challenger", "knockout", "semi", "playoff", "play-off")


def _is_ko(f):
    d = (f.get("description") or "").lower()
    return any(w in d for w in KO_WORDS)


def _probs(f, gender):
    """P(team a), P(draw) for a fixture: live prediction if in progress, else pre-match."""
    a, b = f["teams"]
    if f["state"] == "in":
        row = db.conn().execute("SELECT prediction FROM live WHERE event_id=? AND state='in' ORDER BY ts DESC LIMIT 1",
                                (f["id"],)).fetchone()
        if row:
            pr = json.loads(row["prediction"])
            p1 = pr.get("team1_win")
            if p1 is not None:
                t1 = pr.get("team1")
                pa = p1 if predict.team_name(a) == t1 else max(0.0, 1 - p1 - (pr.get("draw") or 0))
                return pa, pr.get("draw") or 0.0
    pm = predict.pre_match(predict.team_name(a), predict.team_name(b), f["fmt"] or "T20", venue=f.get("venue"))         or {"team1": 0.5, "draw": 0.0}
    return pm["team1"], pm.get("draw", 0.0)


def _h2h(a, b, fmt):
    pm = predict.pre_match(predict.team_name(a), predict.team_name(b), fmt) or {"team1": 0.5}
    p = pm["team1"] / max(pm["team1"] + pm.get("team2", 1 - pm["team1"]), 1e-9)   # knockouts can't be drawn
    return a if random.random() < p else b


def competitions(league_id):
    """One competition per format: an ESPN 'tour' can hold a Test, an ODI and a T20I series, plus warm-up games
    (dropped). Franchise leagues are a single T20 competition."""
    data = fixtures(league_id)
    lg, fx = data["league"], data["fixtures"]
    label = live.league_label(lg)
    if label:
        return [simulate(lg, [f for f in fx if f["fmt"]], label, "T20")]
    out = []
    for fmt in ("Test", "ODI", "T20"):
        sub = [f for f in fx if f["fmt"] == fmt and f["intl"]]
        if sub:
            out.append(simulate(lg, sub, None, fmt))
    return out


def simulate(lg, fx, label, fmt):
    league_id = lg.get("id")
    if not fx:
        return {"error": "No fixtures found."}
    teams = sorted({t for f in fx for t in f["teams"] if not _placeholder(t)})
    gender = "female" if all(t.endswith("Women") for t in teams) else "male"
    kind = "league" if label else ("series" if len(teams) == 2 else "event")
    group = [f for f in fx if not _is_ko(f) and not any(_placeholder(t) for t in f["teams"])]
    played = [f for f in group if f["state"] == "post"]
    todo = [f for f in group if f["state"] != "post"]
    probs = {f["id"]: _probs(f, gender) for f in todo}
    rating = {t: predict.elo(t, fmt) for t in teams}

    base = defaultdict(lambda: {"p": 0, "w": 0, "l": 0, "d": 0, "nr": 0, "pts": 0})
    for f in played:
        a, b = f["teams"]
        for t in (a, b):
            base[t]["p"] += 1
        if f["result"] == "win":
            base[f["winner"]]["w"] += 1
            base[b if f["winner"] == a else a]["l"] += 1
            base[f["winner"]]["pts"] += 2
        elif f["result"] == "draw":
            base[a]["d"] += 1; base[b]["d"] += 1
        else:
            base[a]["nr"] += 1; base[b]["nr"] += 1
            base[a]["pts"] += 1; base[b]["pts"] += 1

    pos_count = defaultdict(Counter)
    titles, finals, playoffs = Counter(), Counter(), Counter()
    exp_pts = Counter()
    series_out = Counter()
    scorelines = Counter()
    for _ in range(SIMS):
        pts = {t: base[t]["pts"] for t in teams}
        wins = {t: base[t]["w"] for t in teams}
        for f in todo:
            a, b = f["teams"]
            pa, pd_ = probs[f["id"]]
            r = random.random()
            if r < pa:
                pts[a] += 2; wins[a] += 1
            elif r < pa + pd_:
                pass
            else:
                pts[b] += 2; wins[b] += 1
        for t in teams:
            exp_pts[t] += pts[t]
        if kind == "series":
            a, b = teams
            series_out[a if wins[a] > wins[b] else b if wins[b] > wins[a] else "drawn"] += 1
            scorelines[(wins[a], wins[b])] += 1
            continue
        order = sorted(teams, key=lambda t: (pts[t], rating[t] + random.random()), reverse=True)
        for i, t in enumerate(order):
            pos_count[t][i + 1] += 1
        if kind == "league":
            fmt_ = PLAYOFF.get(label, "top4")
            if fmt_ == "top3" and len(order) >= 3:
                for t in order[:3]:
                    playoffs[t] += 1
                el = _h2h(order[1], order[2], fmt)
                finals[order[0]] += 1; finals[el] += 1
                titles[_h2h(order[0], el, fmt)] += 1
            elif len(order) >= 4:
                for t in order[:4]:
                    playoffs[t] += 1
                q1w = _h2h(order[0], order[1], fmt)
                q1l = order[1] if q1w == order[0] else order[0]
                elw = _h2h(order[2], order[3], fmt)
                q2w = _h2h(q1l, elw, fmt)
                finals[q1w] += 1; finals[q2w] += 1
                titles[_h2h(q1w, q2w, fmt)] += 1

    pct = lambda n: round(100 * n / SIMS, 1)
    table = []
    for t in teams:
        row = {"team": t, **{k: base[t][k] for k in ("p", "w", "l", "d", "nr", "pts")},
               "exp_points": round(exp_pts[t] / SIMS, 1), "rating": round(rating[t]),
               "limited_history": predict.team_name(t) not in predict._tables()["teams"]}
        if kind == "league":
            row.update({"playoffs": pct(playoffs[t]), "final": pct(finals[t]), "title": pct(titles[t])})
        elif kind == "event":
            row.update({"first": pct(pos_count[t][1]), "top2": pct(pos_count[t][1] + pos_count[t][2]),
                        "top4": pct(sum(pos_count[t][i] for i in range(1, 5)))})
        table.append(row)
    key = {"league": "title", "event": "first"}.get(kind)
    table.sort(key=lambda r: (-(r.get(key) or 0), -r["pts"], -r["exp_points"]) if key else (-r["exp_points"],))
    name = lg.get("name") or ""
    if not label:
        name = f"{name} · {'T20I' if fmt == 'T20' else fmt} series" if kind == "series" else f"{name} · {'T20I' if fmt == 'T20' else fmt}"
    from . import logos
    out = {"league_id": league_id, "name": name, "short": label or lg.get("abbreviation"), "kind": kind, "fmt": fmt,
           "logos": logos.table(teams),
           # only franchise leagues have a real competition logo (tours return a placeholder)
           "league_logo": (((lg.get("logos") or [{}])[0] or {}).get("href") if label else None),
           "played": len(played), "remaining": len(todo), "sims": SIMS, "table": table,
           "upcoming": [{"id": f["id"], "date": f["date"], "description": f["description"], "teams": f["teams"],
                         "state": f["state"], "p": round(probs[f["id"]][0], 3), "draw": round(probs[f["id"]][1], 3),
                         "venue": f.get("venue"), "home": _home_of(f, bool(label))}
                        for f in todo[:12]],
           "results": [{"date": f["date"], "description": f["description"], "teams": f["teams"], "winner": f["winner"],
                        "result": f["result"]} for f in played[-8:]],
           "playoff_format": PLAYOFF.get(label, "top4") if kind == "league" else None,
           "knockouts_listed": sum(1 for f in fx if _is_ko(f))}
    if kind in ("league", "event"):
        try:
            out["insights"] = insights(teams, fmt, rating, todo, probs, bool(label))
        except Exception as e:
            out["insights_error"] = str(e)
    if kind == "series":
        a, b = teams
        out["series"] = {"teams": [a, b], a: pct(series_out[a]), b: pct(series_out[b]), "drawn": pct(series_out["drawn"]),
                         "likely_scores": [{"score": f"{x}-{y}", "p": pct(n)} for (x, y), n in scorelines.most_common(4)]}
    return out


def _placeholder(name):
    n = (name or "").lower()
    return n in ("tba", "tbc", "tbd") or "winner" in n or "loser" in n or "qualifier" in n


def _season_window(league_id):
    """(first, last) fixture dates of the season ESPN lists for a league."""
    fx = fixtures(league_id)["fixtures"]
    ds = [f["date"][:10] for f in fx if f.get("date")]
    return (min(ds), max(ds)) if ds else (None, None)


def ongoing():
    """Every competition in scope that's in progress or starts within 45 days (and off-season cards for the rest)."""
    hit = _cache.get("ongoing")
    if hit and time.time() - hit[0] < 1200:
        return hit[1]
    from datetime import date as _d, timedelta as _td
    today = _d.today()
    seen = {}
    for m in live.panel():
        seen.setdefault(str(m["league_id"]), m["league"])
    off = []
    for lid, short in live.FOLLOWED.items():
        lid = str(lid)
        if lid in seen:
            continue
        try:
            lo, hi = _season_window(lid)
        except Exception:
            lo = hi = None
        if lo and _d.fromisoformat(lo) <= today + _td(days=45) and _d.fromisoformat(hi) >= today - _td(days=3):
            seen[lid] = short
        else:
            off.append({"league_id": lid, "short": short, "off_season": True, "last_season": [lo, hi]})
    out = []
    for lid, name in seen.items():
        try:
            out.extend(competitions(lid))
        except Exception as e:
            out.append({"league_id": lid, "name": name, "error": str(e)})
    for o in off:
        try:
            j = live._get(f"https://site.web.api.espn.com/apis/v2/sports/cricket/{o['league_id']}/standings")
            o["name"] = j.get("name") or o["short"]
            o["next_start"] = (j.get("season") or {}).get("startDate", "")[:10] or None
            o["next_end"] = (j.get("season") or {}).get("endDate", "")[:10] or None
        except Exception:
            o["name"] = o["short"]
    out.extend(off)
    _cache["ongoing"] = (time.time(), out)
    return out


def _home_of(f, club):
    a, b = f["teams"]
    hs = predict.home_side(a, b, f.get("venue"), "male", club)
    return a if hs == 1 else b if hs == -1 else None


def _sig(x):
    import math
    return 1 / (1 + math.exp(-x))


def insights(teams, fmt, rating, todo, probs, club):
    """Why each team is where it is: the pre-match model's factors measured against the average side in this
    field (each turned into percentage points of win chance in a single game), the XI's standout players,
    home/away split and difficulty of the remaining games, recent results, and a one-line summary."""
    W = predict.weights(fmt) or {"rating": 0.0, "xi_matchup": 0.0, "xi_total": 0.0, "home": 0.0}
    xi = {t: predict.last_xi(t, fmt) for t in teams}
    strength = {}
    for t in teams:
        b, w = predict.xi_strength(xi[t], fmt)
        strength[t] = (b or 1.0, w or 1.0, bool(xi[t]))
    known = [strength[t] for t in teams if strength[t][2]] or [(1.0, 1.0, False)]
    avg_b = sum(x[0] for x in known) / len(known)
    avg_w = sum(x[1] for x in known) / len(known)
    avg_r = sum(rating.values()) / len(rating)
    by_rank = sorted(teams, key=lambda t: -rating[t])
    pp = lambda lo: round(100 * (_sig(lo) - 0.5), 1)
    out = {}
    for t in teams:
        b, w, has_xi = strength[t]
        rem = [f for f in todo if t in f["teams"]]
        home = away = neutral = 0
        opp_r, win_p = [], []
        for f in rem:
            a_, b_ = f["teams"]
            opp = b_ if t == a_ else a_
            hs = predict.home_side(t, opp, f.get("venue"), "male", club)
            home += hs == 1
            away += hs == -1
            neutral += hs == 0
            opp_r.append(rating.get(opp, avg_r))
            pa, pdr = probs[f["id"]]
            win_p.append(pa if t == a_ else max(0.0, 1 - pa - pdr))
        n = len(rem) or 1
        terms = {"rating": W["rating"] * (rating[t] - avg_r) / 100,
                 "form": W["xi_matchup"] * ((b - avg_w) - (avg_b - w)) + W["xi_total"] * (b + w - avg_b - avg_w),
                 "home": W["home"] * (home - away) / n if rem else 0.0}
        squad = predict.players(xi[t], fmt)
        bats = sorted(squad, key=lambda p: -p["bat"])[:3]
        bowls = sorted([p for p in squad if p["bowl_balls"] >= 60] or squad, key=lambda p: -p["bowl"])[:3]
        out[t] = {
            "rating": round(rating[t]), "rating_rank": by_rank.index(t) + 1, "field": len(teams),
            "rating_vs_field": round(rating[t] - avg_r),
            "batting": round(b, 3), "bowling": round(w, 3), "has_xi": has_xi,
            "batting_vs_field": round(100 * (b / avg_b - 1), 1), "bowling_vs_field": round(100 * (w / avg_w - 1), 1),
            "edge_pp": {k: pp(v) for k, v in terms.items()}, "edge_total_pp": pp(sum(terms.values())),
            "form_used": bool(W["xi_matchup"] or W["xi_total"]), "home_used": bool(W["home"]),
            "home_game_pp": pp(W["home"]),
            "key_batters": [{"name": p["name"], "rating": round(p["bat"], 2)} for p in bats],
            "key_bowlers": [{"name": p["name"], "rating": round(p["bowl"], 2)} for p in bowls],
            "remaining": len(rem), "home": home, "away": away, "neutral": neutral,
            "schedule_vs_field": round(sum(opp_r) / len(opp_r) - avg_r) if opp_r else None,
            "exp_win_rate": round(sum(win_p) / len(win_p), 3) if win_p else None,
            "recent": predict.recent(t, fmt),
        }
        out[t]["summary"] = _summary(out[t])
    return out


def _summary(x):
    names = {"rating": "their results record (team rating)", "form": "the player form of their XI", "home": "home games"}
    e = x["edge_pp"]
    pos = sorted([k for k in e if e[k] >= 1], key=lambda k: -e[k])
    neg = sorted([k for k in e if e[k] <= -1], key=lambda k: e[k])
    tot = x["edge_total_pp"]
    if tot >= 3:
        head = f"Stronger than the average side in this field, worth about {tot:+.0f} points of win chance a game"
    elif tot <= -3:
        head = f"Weaker than the average side in this field, about {tot:+.0f} points of win chance a game"
    else:
        head = "About level with the average side in this field"
    bits = []
    if pos:
        bits.append("helped by " + " and ".join(names[k] for k in pos))
    if neg:
        bits.append("held back by " + " and ".join(names[k] for k in neg))
    s = head + (", " + "; ".join(bits) if bits else "") + "."
    if x["remaining"]:
        hv = [f"{x[k]} {lbl}" for k, lbl in (("home", "at home"), ("away", "away"), ("neutral", "neutral")) if x[k]]
        sv = x["schedule_vs_field"]
        tough = "" if sv is None or abs(sv) < 15 else (", against tougher-than-average opponents" if sv > 0
                                                         else ", against weaker-than-average opponents")
        s += f" {x['remaining']} games left ({', '.join(hv)}){tough}."
    if x["has_xi"] and x["key_batters"] and x["key_bowlers"]:
        s += f" Best current form: {x['key_batters'][0]['name']} with the bat, {x['key_bowlers'][0]['name']} with the ball."
    return s
