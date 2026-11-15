"""Cricsheet history -> SQLite: every match's details plus its state at the end of each over (the training data).

Cricsheet (cricsheet.org) publishes free ball-by-ball JSON for international and major league cricket. The first
run downloads the full archives; after that only the weekly 'recently added' file is fetched.
"""
import io
import json
import os
import time
import zipfile

import requests

from . import db

BASE = "https://cricsheet.org/downloads/"
# archives to load: men's international cricket + the main T20 franchise leagues
ARCHIVES = ["tests_json.zip", "odis_json.zip", "t20s_json.zip",
            "ipl_json.zip", "bbl_json.zip", "psl_json.zip", "cpl_json.zip", "sat_json.zip", "ilt_json.zip",
            "mlc_json.zip", "bpl_json.zip"]
# competitions in the weekly 'recently added' file that aren't in scope (domestic cricket)
LEAGUES = {"Indian Premier League", "Big Bash League", "Pakistan Super League", "Caribbean Premier League",
           "SA20", "International League T20", "Major League Cricket", "Bangladesh Premier League"}
RECENT = "recently_added_30_json.zip"
FMT = {"Test": "Test", "ODI": "ODI", "ODM": "ODI", "T20": "T20", "IT20": "T20"}   # skip MDM (first-class), The Hundred
UA = {"User-Agent": "XPERT cricket (personal project)"}


def _download(name):
    raw = os.path.join(db.ROOT, "raw")
    os.makedirs(raw, exist_ok=True)
    path = os.path.join(raw, name)
    r = requests.get(BASE + name, headers=UA, timeout=300)
    r.raise_for_status()
    with open(path, "wb") as f:
        f.write(r.content)
    return path


def _have(name):
    path = os.path.join(db.ROOT, "raw", name)
    return path if os.path.exists(path) else None


def _team_key(name, gender):
    return f"{name} Women" if gender == "female" and not name.endswith("Women") else name


def parse(js, cs_id):
    """One Cricsheet match -> (match row, [state rows]) or None if it's a format we don't model."""
    info = js["info"]
    fmt = FMT.get(info.get("match_type"))
    if not fmt or info.get("balls_per_over", 6) != 6:
        return None
    gender = info.get("gender", "male")
    if gender != "male":
        return None   # men's cricket only
    teams = [_team_key(t, gender) for t in info["teams"]]
    inns = [i for i in js.get("innings", []) if not i.get("super_over")]
    if not inns:
        return None
    max_overs = info.get("overs") if fmt != "Test" else None
    if fmt == "T20" and max_overs not in (20, None):
        return None
    out = info.get("outcome", {})
    winner = _team_key(out["winner"], gender) if out.get("winner") else None
    result = "win" if winner else (out.get("result") or "no result")
    first = _team_key(inns[0]["team"], gender)
    team2 = next(t for t in teams if t != first) if first in teams else teams[1]
    mid = f"cs:{cs_id}"
    ev = info.get("event", {})
    if info.get("team_type") == "club" and (ev.get("name") if isinstance(ev, dict) else None) not in LEAGUES:
        return None   # domestic competitions are out of scope

    reg = (info.get("registry") or {}).get("people", {})
    xi = {_team_key(t, gender): ps for t, ps in (info.get("players") or {}).items()}
    pl = {}   # player name -> stats

    def P(name):
        return pl.setdefault(name, {"bat_runs": 0, "bat_balls": 0, "bat_out": 0, "bowl_balls": 0, "bowl_runs": 0, "bowl_wkts": 0})
    states, totals = [], []
    cum = {t: 0 for t in teams}          # Tests: runs per side across innings
    match_balls = 0
    for n, inn in enumerate(inns, 1):
        bat = _team_key(inn["team"], gender)
        bowl = next((t for t in teams if t != bat), None)
        runs = wk = balls = 0
        per_over = []
        tgt = (inn.get("target") or {}).get("runs") if fmt != "Test" else None
        for ov in inn.get("overs", []):
            r_ov = w_ov = 0
            for d in ov.get("deliveries", []):
                r_ov += d["runs"]["total"]
                w_ov += len(d.get("wickets", []))
                ex = d.get("extras", {})
                legal = "wides" not in ex and "noballs" not in ex
                if legal:
                    balls += 1
                    match_balls += 1
                bt, bw = P(d["batter"]), P(d["bowler"])
                bt["bat_runs"] += d["runs"]["batter"]
                if "wides" not in ex:
                    bt["bat_balls"] += 1
                bw["bowl_runs"] += d["runs"]["batter"] + ex.get("wides", 0) + ex.get("noballs", 0)
                if legal:
                    bw["bowl_balls"] += 1
                for w in d.get("wickets", []):
                    P(w["player_out"])["bat_out"] += 1
                    if w.get("kind") not in ("run out", "retired hurt", "retired out", "obstructing the field"):
                        bw["bowl_wkts"] += 1
            runs += r_ov
            wk += w_ov
            per_over.append((r_ov, w_ov))
            last = per_over[-5:]
            states.append({
                "match_id": mid, "innings": n, "over": ov["over"] + 1, "batting": bat, "bowling": bowl,
                "runs": runs, "wickets": wk, "balls": balls,
                "runs_last30": sum(x[0] for x in last), "wkts_last30": sum(x[1] for x in last),
                "target": tgt if (fmt != "Test" and n == 2) else None,
                "lead": (cum[bat] + runs - cum.get(bowl, 0)) if fmt == "Test" else None,
                "match_balls": match_balls if fmt == "Test" else None,
            })
        cum[bat] = cum.get(bat, 0) + runs
        totals.append((n, runs))
    tot = dict(totals)
    for s in states:
        s["innings_total"] = tot.get(s["innings"])
    if fmt != "Test" and tot.get(1) is None:
        return None
    match = {
        "id": mid, "source": "cricsheet", "fmt": fmt, "gender": gender, "team_type": info.get("team_type"),
        "competition": ev.get("name") if isinstance(ev, dict) else str(ev), "start_date": info["dates"][0],
        "venue": info.get("venue"), "city": info.get("city"), "team1": first, "team2": team2,
        "toss_winner": _team_key(info.get("toss", {}).get("winner", ""), gender) or None,
        "toss_decision": info.get("toss", {}).get("decision"),
        "winner": winner, "result": result, "max_overs": max_overs, "method": out.get("method"),
        "first_total": tot.get(1),
    }
    lineup = []
    for team, names in xi.items():
        for nm in names:
            st = pl.get(nm) or P(nm)
            lineup.append({"match_id": mid, "team": team, "player_id": reg.get(nm, nm), "name": nm, **st})
    return match, states, lineup


def load_people():
    """Cricsheet's register: maps its player ids to Cricinfo ids (= ESPN's), so live XIs match the history."""
    import csv
    r = requests.get("https://cricsheet.org/register/people.csv", headers=UA, timeout=120)
    r.raise_for_status()
    rows = [(x["identifier"], x["name"], x.get("key_cricinfo") or None) for x in csv.DictReader(io.StringIO(r.text))]
    c = db.conn()
    c.executemany("INSERT OR REPLACE INTO people(id, name, cricinfo) VALUES (?,?,?)", rows)
    c.commit()
    return len(rows)


def load_zip(path):
    c = db.conn()
    n = 0
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not name.endswith(".json"):
                continue
            cs_id = name.rsplit("/", 1)[-1][:-5]
            try:
                got = parse(json.loads(z.read(name)), cs_id)
            except Exception:
                continue
            if not got:
                continue
            m, states, lineup = got
            # a match we recorded live from ESPN is replaced by Cricsheet's full ball-by-ball copy
            dup = c.execute("SELECT id FROM matches WHERE source='espn' AND start_date=? AND "
                            "((team1=? AND team2=?) OR (team1=? AND team2=?))",
                            (m["start_date"], m["team1"], m["team2"], m["team2"], m["team1"])).fetchall()
            for (did,) in dup:
                c.execute("DELETE FROM states WHERE match_id=?", (did,))
                c.execute("DELETE FROM matches WHERE id=?", (did,))
            c.execute(f"INSERT OR REPLACE INTO matches({','.join(m)}) VALUES ({','.join('?' * len(m))})", list(m.values()))
            c.execute("DELETE FROM states WHERE match_id=?", (m["id"],))
            if states:
                cols = list(states[0])
                c.executemany(f"INSERT INTO states({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                              [list(s.values()) for s in states])
            c.execute("DELETE FROM lineups WHERE match_id=?", (m["id"],))
            if lineup:
                cols = list(lineup[0])
                c.executemany(f"INSERT OR REPLACE INTO lineups({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                              [list(x.values()) for x in lineup])
            n += 1
    c.commit()
    return n


def refresh(full=False):
    """First run (or full=True): every archive. Afterwards: Cricsheet's last-30-days file, at most once a day."""
    done = db.get_meta("history_loaded")
    last = db.get_meta("history_refreshed", 0)
    if done and not full and time.time() - last < 24 * 3600:
        return {"skipped": True}
    names = ARCHIVES if (full or not done) else [RECENT]
    counts = {}
    try:
        counts["people"] = load_people()
    except Exception as e:
        counts["people"] = f"error: {e}"
    for name in names:
        try:
            counts[name] = load_zip(_download(name) if (full or not done or name == RECENT or not _have(name)) else _have(name))
        except Exception as e:
            counts[name] = f"error: {e}"
    db.set_meta("history_loaded", True)
    db.set_meta("history_refreshed", time.time())
    return counts
