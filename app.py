"""FPL Edge web app.

Local:   python app.py                      -> http://127.0.0.1:5000
Hosted:  set PORT (and SECRET_KEY, DATA_DIR) -> serves on 0.0.0.0:$PORT via waitress
"""
import json
import math
import os
import threading
import time
from datetime import timedelta

from flask import Flask, g, jsonify, redirect, request, send_from_directory, session

from fpl import auth, chips, data, elite, live, managers, model, news, rivals, team, tracker
from fpl import optimizer as optimiser
from ucl import account as ucl_account
from ucl import data as ucl_data
from ucl import elite as ucl_elite_mod
from ucl import leagues as ucl_leagues
from ucl import model as ucl_model
from ucl import team as ucl_team_mod
from f1 import data as f1_data
from f1 import model as f1_model
from f1 import team as f1_team
from f1 import track as f1_track

ROOT = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=os.path.join(ROOT, "static"))
app.secret_key = auth.secret_key()
app.config.update(
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SECURE_COOKIES", "0") == "1",  # set to 1 when served over https
)

_cache = {}
_lock = threading.Lock()
MAX_MODELS = 3  # projection models kept in memory (each ~100-150 MB); oldest dropped first


def get_model(horizon, decay):
    key = (horizon, decay)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < 30 * 60:
            return hit[1]
        m = model.build(horizon, decay)
        _cache[key] = (time.time(), m)
        try:  # save this gameweek's projections before the deadline, for the Track record tab
            if m["gws"] and m.get("next_deadline"):
                tracker.snapshot_model("fpl", m["gws"][0], m["next_deadline"], m["players"])
        except Exception as e:
            print("[track] snapshot failed:", e, flush=True)
        models = sorted((k for k in _cache if isinstance(k, tuple)), key=lambda k: _cache[k][0])
        for old in models[:-MAX_MODELS]:
            _cache.pop(old, None)
        return m


# ------------------------------------------------------------------ sign-in
PUBLIC = {"/login", "/api/auth/login", "/api/auth/register", "/api/auth/status", "/api/auth/forgot",
          "/api/auth/reset", "/favicon.ico", "/static/favicon.svg"}


@app.get("/favicon.ico")
def favicon():
    return send_from_directory(app.static_folder, "favicon.svg", mimetype="image/svg+xml")


def current_user():
    email = session.get("email")
    return email if email and email in auth.allowed_emails() else None


@app.before_request
def require_login():
    if request.path in PUBLIC:
        return None
    if current_user():
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": "Please sign in."}), 401
    return redirect("/login")


@app.get("/login")
def login_page():
    return send_from_directory(app.static_folder, "login.html")


@app.post("/api/auth/status")
def auth_status():
    return jsonify({"status": auth.status((request.get_json(force=True) or {}).get("email"))})


@app.post("/api/auth/login")
def auth_login():
    b = request.get_json(force=True) or {}
    user, err = auth.login(b.get("email"), b.get("password"), request.remote_addr or "")
    if err:
        return jsonify({"error": err}), 400
    session.permanent = True
    session["email"], session["username"] = user["email"], user["username"]
    return jsonify({"ok": True, **user})


@app.post("/api/auth/register")
def auth_register():
    b = request.get_json(force=True) or {}
    user, err = auth.register(b.get("email"), b.get("username"), b.get("password"), request.remote_addr or "")
    if err:
        return jsonify({"error": err}), 400
    session.permanent = True
    session["email"], session["username"] = user["email"], user["username"]
    return jsonify({"ok": True, **user})


@app.post("/api/auth/forgot")
def auth_forgot():
    b = request.get_json(force=True) or {}
    base = os.environ.get("BASE_URL") or request.host_url
    sent, _ = auth.start_reset(b.get("email"), base, request.remote_addr or "")
    # same answer whether or not the email has an account
    return jsonify({"ok": True, "emailed": sent,
                    "message": "If that email has an account, a reset link is on its way (check spam too). "
                               "It works for 30 minutes."
                               if sent or os.environ.get("SMTP_HOST") else
                               "Email isn't set up on this server yet, so the reset link has been passed to the admin — "
                               "ask them for it."})


@app.post("/api/auth/reset")
def auth_reset():
    b = request.get_json(force=True) or {}
    user, err = auth.finish_reset(b.get("token"), b.get("password"))
    if err:
        return jsonify({"error": err}), 400
    session.permanent = True
    session["email"], session["username"] = user["email"], user["username"]
    return jsonify({"ok": True, **user})


@app.post("/api/auth/logout")
def auth_logout():
    session.clear()
    return jsonify({"ok": True})


@app.get("/api/auth/me")
def auth_me():
    return jsonify({"email": current_user(), "username": session.get("username")})


def params():
    horizon = max(1, min(int(request.args.get("horizon", 6)), 10))
    decay = max(0.5, min(float(request.args.get("decay", 0.9)), 1.0))
    return horizon, decay


def ids(arg):
    return {int(x) for x in request.args.get(arg, "").split(",") if x.strip().isdigit()}


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/config")
def get_config():
    return jsonify(_config())


@app.post("/api/config")
def set_config():
    # per-user settings; merged, so saving one setting never wipes others (experts, saved plans, ...)
    cfg = _config()
    cfg.update(request.get_json(force=True) or {})
    auth.save_config(current_user(), cfg)
    return jsonify({"ok": True})


@app.get("/api/players")
def players():
    m = get_model(*params())
    return jsonify({k: m[k] for k in ("players", "gws", "current_gw", "weights", "teams", "season", "understat_matched", "sources")}
                   | {"ratings_source": m["ratings"]["source"]})


@app.get("/api/fixtures")
def fixtures():
    m = get_model(*params())
    R = m["ratings"]["teams"]
    rows = []
    for tid, t in m["teams"].items():
        rows.append({"team": t["short"], "name": t["name"], "att": round(R[tid]["att"], 2), "def": round(R[tid]["def"], 2),
                     "gws": [[{"opp": m["teams"][f["opp"]]["short"], "home": f["home"],
                               "gf": round(f["gf"], 2), "ga": round(f["ga"], 2),
                               "congested": f["ctx"]["congested"], "notes": f["ctx"]["notes"],
                               "fdr_att": f["fdr_att"], "fdr_def": f["fdr_def"],
                               "att": round(f["att_mult"], 2), "cs": round(math.exp(-f["ga"]), 2),
                               "date": f["kickoff"].strftime("%a %d %b") if f.get("kickoff") else None}
                              for f in m["fixtures"][tid][g]]
                             for g in m["gws"]]})
    return jsonify({"gws": m["gws"], "teams": rows})


@app.get("/api/team/<int:entry_id>")
def my_team(entry_id):
    m = get_model(*params())
    ft = request.args.get("ft")
    hit = float(request.args.get("hit", 4))
    try:
        res = team.analyse(entry_id, m, int(ft) if ft not in (None, "") else None, hit,
                           locked=ids("lock"), banned=ids("ban"), opt_players=_diff_players("fpl", m))
        res["diff_mode"] = request.args.get("diff") == "1"
        res["top_eo"] = getattr(g, "top_eo", None)
    except Exception as e:
        return jsonify({"error": f"Could not load team {entry_id}: {e}"}), 400
    _save_user_rec("fpl", m, res)
    return jsonify(res)


DIFF_WEIGHT = 0.5  # how hard differential mode leans away from top-1k picks


def _diff_players(comp, m):
    """Differential mode: value each player by the ground they'd gain on the top 1k, i.e. projected points
    discounted by how many top managers already have them (captaincy counts double in effective ownership)."""
    if request.args.get("diff") != "1":
        return None
    try:
        if comp == "ucl":
            E = _cached(f"ucl_elite_{current_user()}", 3600, lambda: ucl_elite_mod.build(current_user(), m))
        else:
            experts = _config().get("experts", [])
            E = _cached("elite_" + ",".join(str(x.get("id")) for x in experts), 3600,
                        lambda: elite.build(data.bootstrap(), experts))
        eo = (E.get("top1k") or {}).get("eo_map") or {}
        g.top_eo = {str(k): v for k, v in eo.items()}
    except Exception:
        return None
    out = []
    for p in m["players"]:
        f = 1 - DIFF_WEIGHT * min(float(eo.get(p["id"], eo.get(str(p["id"]), 0))), 200) / 200
        out.append({**p, "xp": [round(x * f, 3) for x in p["xp"]]})
    return out


def _save_user_rec(comp, m, res):
    """Remember what we recommended to this user for the coming gameweek (scored later on Track record)."""
    try:
        best = res.get("best") or {}
        by = {p["id"]: p for p in m["players"]}
        xi = best.get("xi_next") or [p["id"] for p in res["squad"] if p.get("slot", 99) <= 11]
        cap = (best.get("captains") or [None])[0] or max(xi, key=lambda i: by[i]["xp"][0])
        tracker.snapshot_user(comp, m["gws"][0], m.get("next_deadline"), current_user(), {
            "squad": best.get("squad") or [p["id"] for p in res["squad"]], "xi": xi, "captain": cap,
            "xi_xp": round(sum(by[i]["xp"][0] for i in xi) + by[cap]["xp"][0], 2),
            "transfers": [{"out": pr["out"], "in": pr["in"],
                           "gain_next": round(by[pr["in"]]["xp"][0] - by[pr["out"]]["xp"][0], 2)}
                          for pr in best.get("pairs", [])],
            "advice": res.get("advice"),
        })
    except Exception as e:
        print("[track] user snapshot failed:", e, flush=True)


@app.get("/api/league/<int:league_id>")
def league(league_id):
    m = get_model(*params())
    entry = request.args.get("entry", type=int)
    try:
        return jsonify(rivals.analyse(league_id, entry, m))
    except Exception as e:
        return jsonify({"error": f"Could not load league {league_id}: {e}"}), 400


@app.get("/api/insights")
def insights():
    m = get_model(*params())
    return jsonify({"team_splits": m["team_splits"], "injury_model": m["sources"].get("injury_model"),
                    "load_priors": m["sources"].get("load_priors"), "gws": m["gws"]})


@app.get("/api/managers")
def manager_profiles():
    with _lock:
        hit = _cache.get("managers")
        if not hit or time.time() - hit[0] > 6 * 3600:
            hit = (time.time(), managers.build(data.bootstrap()))
            _cache["managers"] = hit
    return jsonify(hit[1])


@app.get("/api/chips/<int:entry_id>")
def chip_plan(entry_id):
    try:
        boot = data.bootstrap()
        nxt = next((e["id"] for e in boot["events"] if e["is_next"]), 38)
        window_end = min([c["stop_event"] for c in boot["chips"] if c["start_event"] <= nxt <= c["stop_event"]] or [nxt])
        horizon = max(1, min(window_end - nxt + 1 + chips.WC_SPAN - 1, 16, 39 - nxt))
        m = get_model(horizon, 1.0)
        ft = request.args.get("ft")
        t = team.analyse(entry_id, m, int(ft) if ft not in (None, "") else None, 4, with_scenarios=False)
        lid = request.args.get("league", type=int)
        lg = rivals.analyse(lid, entry_id, m) if lid else None
        return jsonify(chips.plan(m, t, lg))
    except Exception as e:
        return jsonify({"error": f"Chip planner failed: {e}"}), 400


def _cached(key, ttl, fn):
    with _lock:
        hit = _cache.get(key)
        if not hit or time.time() - hit[0] > ttl:
            hit = (time.time(), fn())
            _cache[key] = hit
    return hit[1]


def _config():
    """The signed-in user's own settings (team ID, league, plans, experts)."""
    email = current_user()
    return auth.load_config(email) if email else {}


@app.get("/api/elite")
def elite_view():
    experts = _config().get("experts", [])
    key = "elite_" + ",".join(str(x.get("id")) for x in experts)
    try:
        return jsonify(_cached(key, 3600, lambda: elite.build(data.bootstrap(), experts)))
    except Exception as e:
        return jsonify({"error": f"Top-10k data failed: {e}"}), 400


@app.get("/api/live")
def live_view():
    try:
        return jsonify(live.build(data.bootstrap(), request.args.get("entry", type=int), request.args.get("league", type=int)))
    except Exception as e:
        return jsonify({"error": f"Live data failed: {e}"}), 400


@app.get("/api/news")
def news_view():
    m = get_model(*params())
    return jsonify(_cached("news", 1800, lambda: news.build(data.bootstrap(), m["players"])))


@app.get("/api/bestxi")
def best_xi():
    """Best possible squad for each upcoming GW on a £100m budget (unconstrained by your team), plus the
    official Dream Teams of finished gameweeks."""
    horizon, decay = params()
    m = get_model(horizon, decay)

    def solve():
        T = len(m["gws"])
        out = []
        for t in range(T):
            w = [1.0 if k == t else 0.0 for k in range(T)]
            r = optimiser.optimise(m["players"], [], {}, 1000, 15, w, max_transfers=15, hit_cost=0,
                                   bench_weight=0.0, pool_sizes=optimiser.CHIP_POOL)
            if r:
                by = {p["id"]: p for p in m["players"]}
                out.append({"gw": m["gws"][t], "xi": r["xi_next"], "bench": r["bench_next"], "captain": r["captains"][0],
                            "xp": round(sum(by[i]["xp"][t] for i in r["xi_next"]) + by[r["captains"][0]]["xp"][t], 1),
                            "cost": round(sum(by[i]["now_cost"] for i in r["squad"]) / 10, 1),
                            "xp_by_id": {i: by[i]["xp"][t] for i in r["squad"]}})
        boot = data.bootstrap()
        dream = []
        for ev in boot["events"]:
            if ev["finished"]:
                try:
                    d = data._get(f"{data.FPL}/dream-team/{ev['id']}/", f"dream_{ev['id']}", 30 * 24 * 3600)
                    dream.append({"gw": ev["id"], "team": d["team"], "top": d.get("top_player"),
                                  "points": sum(x["points"] for x in d["team"])})
                except Exception:
                    pass
        return {"projected": out, "dream": dream}

    return jsonify(_cached(f"bestxi_{horizon}", 1800, solve))


# ------------------------------------------------------------------ UCL Fantasy
def get_ucl_model(horizon=6, decay=0.9):
    key = ("ucl", horizon, decay)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < 30 * 60:
            return hit[1]
        m = ucl_model.build(horizon, decay)
        _cache[key] = (time.time(), m)
        try:
            if m["gws"] and m.get("next_deadline"):
                tracker.snapshot_model("ucl", m["gws"][0], m["next_deadline"], m["players"])
        except Exception as e:
            print("[track] ucl snapshot failed:", e, flush=True)
        return m


def _ucl_params():
    return max(1, min(int(request.args.get("horizon", 6)), 8)), max(0.5, min(float(request.args.get("decay", 0.9)), 1.0))


@app.get("/api/ucl/players")
def ucl_players():
    try:
        m = get_ucl_model(*_ucl_params())
    except Exception as e:
        return jsonify({"error": f"UCL data unavailable: {e}"}), 400
    return jsonify({k: m[k] for k in ("players", "gws", "current_gw", "weights", "teams", "season", "sources", "rules",
                                      "deadline_text", "calibration")} | {"understat_matched": 0, "comp": "ucl"})


@app.get("/api/ucl/fixtures")
def ucl_fixtures():
    m = get_ucl_model(*_ucl_params())
    R = m["ratings"]["teams"]
    rows = []
    for tid, t in m["teams"].items():
        if tid not in R:
            continue
        rows.append({"team": t["short"], "name": t["name"], "att": round(R[tid]["att"], 2), "def": round(R[tid]["def"], 2),
                     "gws": [[{"opp": m["teams"][f["opp"]]["short"], "home": f["home"], "gf": round(f["gf"], 2),
                               "ga": round(f["ga"], 2), "congested": False, "notes": [], "fdr_att": f["fdr_att"],
                               "fdr_def": f["fdr_def"], "att": round(f["att_mult"], 2), "cs": round(math.exp(-f["ga"]), 2),
                               "date": f["kickoff"].strftime("%a %d %b") if f.get("kickoff") else None}
                              for f in m["fixtures"][tid][g]] for g in m["gws"]]})
    return jsonify({"gws": m["gws"], "teams": rows})


def _sync_ucl_squad(m):
    """If this user has connected UEFA, pull their real squad and bank from UEFA (no manual entry needed)."""
    cfg = _config().get("ucl") or {}
    sess = ucl_account.load(current_user() or "")
    if not sess:
        return cfg, None
    try:
        S = ucl_account.Session(sess)
        md = m["gws"][0] if m["gws"] else 1
        t = S.my_team(md, 1)
        ids_ = [int(p["id"]) for p in (t or {}).get("playerid", [])]
        if len(ids_) == 15:
            cfg = {**cfg, "squad": ids_, "bank": float(t.get("teamBalance") or 0), "synced": time.time()}
            new = _config()
            new["ucl"] = cfg
            auth.save_config(current_user(), new)
        leagues = ucl_leagues.my_leagues(current_user())
        return cfg, leagues
    except Exception as e:
        return cfg, {"error": str(e)}


@app.get("/api/ucl/team")
def ucl_team():
    m = get_ucl_model(*_ucl_params())
    cfg, lg = _sync_ucl_squad(m)
    if request.args.get("ft") not in (None, ""):
        cfg = {**cfg, "ft": int(request.args["ft"])}
    res = ucl_team_mod.analyse(m, cfg, float(request.args.get("hit", 4)), locked=ids("lock"), banned=ids("ban"),
                               opt_players=_diff_players("ucl", m))
    res["diff_mode"] = request.args.get("diff") == "1"
    res["top_eo"] = getattr(g, "top_eo", None)
    if lg and not lg.get("error"):
        res.setdefault("entry", {})["leagues"] = lg["leagues"]
        res["entry"]["overall_rank"] = lg.get("world_rank")
        res["uefa_connected"] = True
    elif lg and lg.get("error"):
        res["uefa_error"] = lg["error"]
    if not res.get("needs_squad"):
        _save_user_rec("ucl", m, res)
    return jsonify(res)


@app.get("/api/ucl/chips")
def ucl_chips():
    m = get_ucl_model(*_ucl_params())
    return jsonify(ucl_team_mod.chips(m, _config().get("ucl") or {}))


@app.get("/api/ucl/bestxi")
def ucl_bestxi():
    m = get_ucl_model(*_ucl_params())

    def solve():
        T, by, out = len(m["gws"]), {p["id"]: p for p in m["players"]}, []
        for t in range(T):
            w = [1.0 if k == t else 0.0 for k in range(T)]
            r = optimiser.optimise(m["players"], [], {}, int(m["rules"]["budget"] * 10), 15, w, max_transfers=15,
                                   hit_cost=0, bench_weight=0.0, pool_sizes=optimiser.CHIP_POOL, team_limit=m["rules"]["team_limit"])
            if r:
                out.append({"gw": m["gws"][t], "xi": r["xi_next"], "bench": r["bench_next"], "captain": r["captains"][0],
                            "xp": round(sum(by[i]["xp"][t] for i in r["xi_next"]) + by[r["captains"][0]]["xp"][t], 1),
                            "cost": round(sum(by[i]["now_cost"] for i in r["squad"]) / 10, 1),
                            "xp_by_id": {i: by[i]["xp"][t] for i in r["squad"]}})
        return {"projected": out, "dream": []}
    return jsonify(_cached(f"ucl_bestxi_{len(m['gws'])}", 1800, solve))


@app.get("/api/ucl/news")
def ucl_news():
    m = get_ucl_model(*_ucl_params())

    def build():
        teams = m["teams"]
        inj = [{"id": p["id"], "name": p["name"], "team": p["team_short"], "pos": p["pos_id"], "price": p["price"],
                "own": p["own"], "status": {"a": "Available", "d": "Doubtful", "i": "Injured", "u": "Not in squad"}.get(p["status"], p["status"]),
                "chance_next": p["chance"], "chance_this": None, "news": p["news"], "news_added": None,
                "fotmob_return": (p.get("workload") or {}).get("injury_text"), "articles": [],
                "exp_mins": p["exp_mins"], "xp_next": p["xp_next"]}
               for p in m["players"] if p["status"] in ("i", "d") or ("Unlikely" in (p["news"] or "") and p["own"] >= 1)]
        inj.sort(key=lambda x: (x["chance_next"] if x["chance_next"] is not None else 100, -x["own"]))
        # UEFA competitions: a ban after the 3rd yellow card, then after the 5th, 7th, ...
        susp = [{"id": p["id"], "name": p["name"], "team": p["team_short"], "pos": p["pos_id"], "yellows": p["yellows"],
                 "limit": p["yellows"] + 1, "deadline_gw": None, "ban_games": 1, "own": p["own"],
                 "state": "One booking from a ban"} for p in m["players"] if p["yellows"] in (2, 4, 6)]
        arts = []
        try:
            from fpl import news as fnews
            arts = fnews._feed("BBC Sport", "https://feeds.bbci.co.uk/sport/football/champions-league/rss.xml")
            arts = [{**a, "when": a["when"].strftime("%d %b %H:%M") if a["when"] else None} for a in arts[:30]]
        except Exception:
            pass
        return {"injuries": inj, "suspensions": susp, "articles": arts, "sources": {"UEFA": len(inj), "BBC Sport": len(arts)},
                "fetched": time.time()}
    return jsonify(_cached("ucl_news", 1800, build))


@app.get("/api/ucl/managers")
def ucl_managers():
    m = get_ucl_model(*_ucl_params())

    def build():
        from fpl import fotmob as fm_mod
        teams = {tid: fm_mod.team(fid) for tid, fid in m["u2f"].items()}
        meta = {tid: {"name": t["name"], "short_name": t["short"]} for tid, t in m["teams"].items()}
        current = {}
        for p in m["players"]:
            current.setdefault(p["team"], []).append({"id": p["id"], "web_name": p["name"], "element_type": p["pos_id"],
                                                      "total_points": p["total_points"], "now_cost": p["now_cost"]})
        return managers.build(data.bootstrap(), ctx={"teams": teams, "meta": meta, "current": current,
                                                     "positions": m["fm_positions"]})
    try:
        return jsonify(_cached("ucl_managers", 6 * 3600, build))
    except Exception as e:
        return jsonify({"error": f"Manager profiles failed: {e}"}), 400


@app.get("/api/ucl/leagues")
def ucl_my_leagues():
    try:
        return jsonify(ucl_leagues.my_leagues(current_user()))
    except Exception as e:
        return jsonify({"error": str(e)}), 400


@app.get("/api/ucl/league/<int:league_id>")
def ucl_league(league_id):
    m = get_ucl_model(*_ucl_params())
    try:
        return jsonify(ucl_leagues.league(current_user(), league_id, m))
    except Exception as e:
        return jsonify({"error": f"Could not load UCL league: {e}"}), 400


@app.get("/api/ucl/elite")
def ucl_elite():
    m = get_ucl_model(*_ucl_params())
    try:
        return jsonify(_cached(f"ucl_elite_{current_user()}", 3600, lambda: ucl_elite_mod.build(current_user(), m)))
    except Exception as e:
        return jsonify({"error": f"UCL top 1k unavailable: {e}"}), 400


@app.get("/api/ucl/insights")
def ucl_insights():
    m = get_ucl_model(*_ucl_params())
    return jsonify({"team_splits": [], "injury_model": m["sources"].get("injury_model"),
                    "load_priors": m["sources"].get("load_priors"), "gws": m["gws"]})


@app.get("/api/ucl/live")
def ucl_live():
    """Points so far this matchday for the saved squad (from the live player feed)."""
    cons = ucl_data.constraints()
    md = cons["matchdayId"]
    cur = ucl_data.players(md)
    squad = set((_config().get("ucl") or {}).get("squad") or [])
    rows = [{"id": int(p["id"]), "name": p["pDName"], "team": p.get("cCode"), "pos": p["skill"],
             "live_points": int(float(p.get("curGDPts") or 0)), "total": int(float(p.get("totPts") or 0)),
             "minutes": int(float(p.get("minsPlyd") or 0)), "potm": int(float(p.get("mOM") or 0))}
            for p in cur if int(p["id"]) in squad]
    return jsonify({"md": md, "players": rows, "live_points": sum(r["live_points"] for r in rows),
                    "deadline": cons.get("deadline")})


def _ucl_actuals(md):
    """Points scored in matchday `md` = cumulative points in the md+1 feed minus the md feed."""
    a = {p["id"]: p for p in ucl_data.players(md)}
    b = {p["id"]: p for p in ucl_data.players(md + 1)}
    f = lambda p, k: float(p.get(k) or 0)
    return {str(int(pid)): {"points": int(f(pb, "totPts") - f(a.get(pid, {}), "totPts")),
                            "minutes": int(f(pb, "minsPlyd") - f(a.get(pid, {}), "minsPlyd"))} for pid, pb in b.items()}


def ucl_track_job():
    get_ucl_model(6, 0.9)
    cur = ucl_data.constraints()["matchdayId"]
    done = {e["gw"] for e in tracker.summary("ucl")["evaluated"]}
    for md in tracker.summary("ucl")["snapshots"]:
        if md < cur and md not in done:
            tracker.evaluate("ucl", md, _ucl_actuals(md))
            print(f"[track] evaluated UCL MD{md}", flush=True)


@app.get("/api/track")
def track_view():
    comp = request.args.get("comp", "fpl")
    return jsonify(tracker.summary(comp, current_user()))


def _fpl_actuals(gw):
    live_ = data._get(f"{data.FPL}/event/{gw}/live/", f"live_final_{gw}", 30 * 24 * 3600)
    return {str(el["id"]): {"points": el["stats"]["total_points"], "minutes": el["stats"]["minutes"]}
            for el in live_["elements"]}


def track_job():
    """Every few hours: make sure the coming gameweek is snapshotted, and score finished ones."""
    while True:
        try:
            get_model(6, 0.9)  # builds (and snapshots) if the cached model is stale
            boot = data.bootstrap()
            done = {e["gw"] for e in tracker.summary("fpl")["evaluated"]}
            for ev in boot["events"]:
                snap = os.path.join(tracker._dir("fpl"), f"gw{ev['id']}_model.json")
                if ev["finished"] and ev.get("data_checked") and ev["id"] not in done and os.path.exists(snap):
                    tracker.evaluate("fpl", ev["id"], _fpl_actuals(ev["id"]))
                    print(f"[track] evaluated FPL GW{ev['id']}", flush=True)
            if "ucl_track_job" in globals():
                ucl_track_job()
        except Exception as e:
            print("[track] job error:", e, flush=True)
        try:  # F1: back-test finished races (feeds the live calibration); cached per round
            last = len(f1_data.results(f1_model.SEASON))
            n_before = f1_track.live_calibration(last)["driver"]["n"]
            f1_track.summary("", last)
            if f1_track.live_calibration(last)["driver"]["n"] != n_before:
                _cache.pop("f1_model", None)
        except Exception as e:
            print("[f1 track] job error:", e, flush=True)
        time.sleep(3 * 3600)


# ------------------------------------------------------------------ F1 Fantasy
_f1_lock = threading.Lock()


def get_f1_model():
    with _f1_lock:
        hit = _cache.get("f1_model")
        if hit and time.time() - hit[0] < 30 * 60:
            return hit[1]
        m = f1_model.build()
        # nudge projections with what the back-test learned about systematic over/under-estimation
        try:
            cal = f1_track.live_calibration(m["last_round"])
            for p in m["players"]:
                p["xp"] = [f1_track.apply_calibration(x, p["kind"], cal) for x in p["xp"]]
                for row in p["proj"]:
                    row["xp"] = f1_track.apply_calibration(row["xp"], p["kind"], cal)
            m["calibration"] = cal
        except Exception as e:
            print("[f1] calibration skipped:", e, flush=True)
        _cache["f1_model"] = (time.time(), m)
        return m


def _public(m):
    return {k: v for k, v in m.items() if not k.startswith("_")}


def _f1_cfg():
    return _config().get("f1") or {}


def _simple():
    return request.args.get("simple", "1") != "0"


@app.get("/api/f1/overview")
def f1_overview():
    try:
        m = get_f1_model()
    except Exception as e:
        return jsonify({"error": f"F1 data unavailable: {e}"}), 400
    return jsonify(_public(m) | {"glossary": f1_team.GLOSSARY})


@app.get("/api/f1/team")
def f1_my_team():
    m = get_f1_model()
    cfg = _f1_cfg()
    horizon = max(1, min(int(request.args.get("horizon", cfg.get("horizon") or 3)), 8))
    try:
        res = f1_team.analyse(m, cfg, horizon, request.args.get("ft"), cfg.get("chips_used") or [],
                              locked=ids("lock"), banned=ids("ban"), simple=_simple())
    except Exception as e:
        return jsonify({"error": f"F1 optimiser failed: {e}"}), 400
    if not res.get("needs_squad") and res["scenarios"]:
        try:
            by = {p["id"]: p for p in m["players"]}
            s0 = res["scenarios"][0]["steps"][0]
            f1_track.snapshot_user(current_user(), res["races"][0]["gameday"], res["races"][0]["deadline"], {
                "team": s0["team"], "drs": s0["drs"], "xp": s0["xp"], "codes": [by[i]["code"] for i in s0["team"]],
                "transfers": [[by[o]["code"], by[i]["code"]] for o, i in zip(s0["out"], s0["in"])]})
        except Exception as e:
            print("[f1 track] snapshot failed:", e, flush=True)
    return jsonify(res)


@app.post("/api/f1/team")
def f1_save_team():
    body = request.get_json(force=True) or {}
    cfg = _config()
    f1 = cfg.get("f1") or {}
    for k in ("squad", "bank", "ft", "chips_used", "horizon"):
        if k in body:
            f1[k] = body[k]
    if "squad" in body:
        sq = [int(i) for i in body["squad"]]
        by = {p["id"]: p for p in get_f1_model()["players"]}
        kinds = [by[i]["kind"] for i in sq if i in by]
        if len(sq) != 7 or kinds.count("driver") != 5 or kinds.count("constructor") != 2:
            return jsonify({"error": "Pick exactly 5 drivers and 2 constructors."}), 400
        f1["squad"] = sq
    cfg["f1"] = f1
    auth.save_config(current_user(), cfg)
    return jsonify({"ok": True, "f1": f1})


@app.get("/api/f1/best")
def f1_best():
    m = get_f1_model()
    return jsonify(_cached("f1_best", 1800, lambda: {"rows": f1_team.best_teams(m)}))


@app.get("/api/f1/grid")
def f1_grid():
    m = get_f1_model()
    gd = request.args.get("gameday", type=int) or (m["upcoming"] or [0])[0]
    pid = request.args.get("driver", type=int)
    try:
        return jsonify(f1_model.grid_scenarios(m, gd, pid))
    except Exception as e:
        return jsonify({"error": f"Grid simulation failed: {e}"}), 400


@app.get("/api/f1/circuit/<cid>")
def f1_circuit(cid):
    m = get_f1_model()
    return jsonify(f1_model.circuit_view(m, cid))


@app.get("/api/f1/track")
def f1_track_view():
    m = get_f1_model()
    try:
        return jsonify(_cached(f"f1_track_{current_user()}", 1800, lambda: f1_track.summary(current_user(), m["last_round"])))
    except Exception as e:
        return jsonify({"error": f"Track record failed: {e}"}), 400


@app.get("/api/status")
def data_status():
    return jsonify({"sources": data.freshness(), "now": time.time()})


@app.post("/api/refresh")
def refresh():
    data.clear_cache(keep_elements=request.args.get("full") != "1")
    _cache.clear()
    return jsonify({"ok": True})


if __name__ == "__main__":
    from waitress import serve
    threading.Thread(target=track_job, daemon=True).start()

    def warm_job():
        """Rebuild the projections every 2 hours so pages open instantly (and the server never sits idle)."""
        time.sleep(60)
        while True:
            for fn in (lambda: get_model(6, 0.9), lambda: get_ucl_model(6, 0.9), get_f1_model):
                try:
                    fn()
                except Exception as e:
                    print("[warm] failed:", e, flush=True)
            time.sleep(2 * 3600)
    if os.environ.get("PORT"):  # hosted only
        threading.Thread(target=warm_job, daemon=True).start()
    port = int(os.environ.get("PORT", 5000))
    # hosted (PORT set): listen on all interfaces; local: this PC only. HOST overrides either.
    host = os.environ.get("HOST") or ("0.0.0.0" if os.environ.get("PORT") else "127.0.0.1")
    print(f"FPL Edge running at http://{'127.0.0.1' if host == '127.0.0.1' else host}:{port}")
    serve(app, host=host, port=port, threads=12, channel_timeout=600)
