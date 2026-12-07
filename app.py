"""FPL Edge web app.

Local:   python app.py                      -> http://127.0.0.1:5000
Hosted:  set PORT (and SECRET_KEY, DATA_DIR) -> serves on 0.0.0.0:$PORT via waitress
"""
import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from flask import Flask, g, jsonify, redirect, request, send_from_directory, session

from fpl import activity, auth, chips, data, elite, history, live, managers, model, news, predict, proven, recap, rivals, similar, team, tracker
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
_key_locks = {}
_key_locks_guard = threading.Lock()
MAX_MODELS = 3  # projection models kept in memory (each ~100-150 MB); oldest dropped first


def _key_lock(key):
    with _key_locks_guard:
        return _key_locks.setdefault(key, threading.Lock())


def _cached(key, ttl, fn):
    """Memoise fn() under `key` for `ttl` seconds.

    Each key has its own lock, so one slow build (e.g. a data source hanging) never blocks other pages.
    While a stale value exists and someone else is already rebuilding it, the stale value is served
    instead of queueing behind the rebuild.
    """
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    lk = _key_lock(key)
    if hit:
        if not lk.acquire(blocking=False):
            return hit[1]
    else:
        lk.acquire()
    try:
        hit = _cache.get(key)  # another thread may have finished the build while we waited
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        value = fn()
        _cache[key] = (time.time(), value)
        return value
    finally:
        lk.release()


def get_model(horizon, decay):
    def build():
        m = model.build(horizon, decay)
        try:  # save this gameweek's projections before the deadline, for the Track record tab
            if m["gws"] and m.get("next_deadline"):
                tracker.snapshot_model("fpl", m["gws"][0], m["next_deadline"], m["players"])
        except Exception as e:
            print("[track] snapshot failed:", e, flush=True)
        return m

    m = _cached((horizon, decay), 30 * 60, build)
    models = sorted((k for k in list(_cache) if isinstance(k, tuple)), key=lambda k: _cache[k][0])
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
    email = current_user()
    if email:
        activity.seen(email)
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
    activity.signed_in(user["email"], "signed in")
    session.permanent = True
    session["email"], session["username"] = user["email"], user["username"]
    return jsonify({"ok": True, **user})


@app.post("/api/auth/register")
def auth_register():
    b = request.get_json(force=True) or {}
    user, err = auth.register(b.get("email"), b.get("username"), b.get("password"), request.remote_addr or "")
    if err:
        return jsonify({"error": err}), 400
    activity.signed_in(user["email"], "created account")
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
    activity.signed_in(user["email"], "reset password")
    session.permanent = True
    session["email"], session["username"] = user["email"], user["username"]
    return jsonify({"ok": True, **user})


@app.post("/api/auth/logout")
def auth_logout():
    session.clear()
    return jsonify({"ok": True})


@app.get("/api/auth/me")
def auth_me():
    return jsonify({"email": current_user(), "username": session.get("username"), "admin": auth.is_admin(current_user())})


def _fpl_score(entry_id):
    """Official score of one FPL team, for the Users tab."""
    try:
        info, hist = data.entry(int(entry_id)), data.entry_history(int(entry_id))
        chip = {c["event"]: c["name"] for c in hist.get("chips", [])}
        return {"id": int(entry_id), "name": info.get("name"), "total": info.get("summary_overall_points"),
                "manager": f'{info.get("player_first_name", "")} {info.get("player_last_name", "")}'.strip(),
                "rank": info.get("summary_overall_rank"),
                # net of hits, so the weeks add up to the total
                "weeks": [{"gw": r["event"], "points": r["points"] - r["event_transfers_cost"], "chip": chip.get(r["event"])}
                          for r in hist.get("current", [])]}
    except Exception as e:
        return {"id": entry_id, "error": f"FPL didn't return this team ({type(e).__name__})", "weeks": []}


@app.get("/api/admin/users")
def admin_users():
    """Every account: when it was last used, its teams and their scores, plus the activity log. Admin only."""
    if not auth.is_admin(current_user()):
        return jsonify({"error": "Only the admin can see this."}), 403
    act, accounts = activity.snapshot(), auth.accounts()
    try:
        f1_last = len(f1_data.results(f1_model.SEASON))
    except Exception:
        f1_last = 0
    users, wanted = [], set()
    for email in sorted(auth.allowed_emails() | set(accounts)):
        acc, a, cfg = accounts.get(email), act["users"].get(email, {}), auth.load_config(email)
        saved = str(cfg.get("teamId") or "").strip()
        saved = saved if saved.isdigit() else None
        team_ids = list(dict.fromkeys(([saved] if saved else []) + list(a.get("teams", {}))))
        wanted.update(team_ids)
        other = []
        if len((cfg.get("ucl") or {}).get("squad") or []) == 15:
            other.append({"game": "UCL", "weeks": [{"gw": r["gw"], "points": r["xi_points"]}
                                                   for r in tracker.summary("ucl", email)["mine"]]})
        if (cfg.get("f1") or {}).get("squad"):
            try:
                weeks = f1_track.user_scores(email, f1_last)
            except Exception:
                weeks = []
            other.append({"game": "F1", "weeks": weeks})
        # before logging existed, the last settings save is the best evidence of use
        path = auth.config_path(email)
        users.append({"email": email, "username": acc["username"] if acc else None, "created": acc["created"] if acc else None,
                      "last_seen": a.get("last_seen") or (os.path.getmtime(path) if os.path.exists(path) else None),
                      "visits": a.get("visits", 0), "signins": a.get("signins", 0),
                      "team_ids": team_ids, "saved_team": saved, "other": other})
    with ThreadPoolExecutor(6) as ex:
        scores = dict(zip(wanted, ex.map(_fpl_score, wanted)))
    for u in users:
        u["fpl"] = [{**scores[i], "saved": i == u["saved_team"]} for i in u.pop("team_ids")]
    users.sort(key=lambda u: -(u["last_seen"] or 0))
    return jsonify({"users": users, "log": act["log"][::-1], "since": act["since"]})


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


@app.get("/api/cups")
def cup_fixtures():
    """Per club and gameweek: the league match, then the cup/European games before the next gameweek starts."""
    m = get_model(*params())
    ev = {e["id"]: e["deadline_time_epoch"] for e in data.bootstrap()["events"]}
    now, rows = time.time(), []
    for tid, t in m["teams"].items():
        weeks = []
        for k, gw in enumerate(m["gws"]):
            lo = now if k == 0 else ev[gw]  # the first column also holds games still to come before its deadline
            hi = ev.get(gw + 1, ev[gw] + 7 * 86400)
            pl = [f for f in m["fixtures"][tid][gw] if f.get("kickoff")]
            extra = []
            for f in m["cups"].get(tid, []):
                ts = f["date"].timestamp()
                if not lo <= ts < hi:
                    continue
                # nearest league match either side, to flag short rest
                gaps = [abs((x["kickoff"] - f["date"]).total_seconds()) / 86400 for g in m["gws"] for x in m["fixtures"][tid][g]
                        if x.get("kickoff")]
                extra.append({"ts": ts, "comp": f["comp"], "opp": f["opp"], "home": f["home"], "tentative": f["tentative"],
                              "gap": round(min(gaps), 1) if gaps and not f["tentative"] else None})
            weeks.append({"pl": [{"ts": f["kickoff"].timestamp(), "opp": m["teams"][f["opp"]]["short"], "home": f["home"],
                                  "fdr": f["fdr_att"], "congested": f["ctx"]["congested"]} for f in pl], "extra": extra})
        rows.append({"id": tid, "team": t["short"], "name": t["name"], "weeks": weeks,
                     "total": sum(len(w["extra"]) for w in weeks)})
    return jsonify({"gws": m["gws"], "teams": rows, "sources": m["sources"]["cups"]})


@app.get("/api/team/<int:entry_id>")
def my_team(entry_id):
    m = get_model(*params())
    ft = request.args.get("ft")
    hit = float(request.args.get("hit", 4))
    try:
        res = team.analyse(entry_id, m, int(ft) if ft not in (None, "") else None, hit,
                           locked=ids("lock"), banned=ids("ban"), opt_players=_diff_players("fpl", m),
                           max_k=request.args.get("maxk", type=int))
        res["diff_mode"] = request.args.get("diff") == "1"
        res["follow_mode"] = request.args.get("follow") == "1" and not res["diff_mode"]
        res["follow_pending"] = getattr(g, "follow_pending", False)
        res["top_eo"] = getattr(g, "top_eo", None)
    except Exception as e:
        return jsonify({"error": f"Could not load team {entry_id}: {e}"}), 400
    activity.team(current_user(), entry_id, res["entry"]["name"])
    _save_user_rec("fpl", m, res)
    return jsonify(res)


DIFF_WEIGHT = 0.5  # how hard differential mode leans away from top-1k picks
FOLLOW_OWN = 0.15     # follow-the-proven: up to +15% for a player every proven manager owns
FOLLOW_MOVE = 0.5     # ... and +/- for net buying/selling (a player 10% of them just bought gets +5%)
_proven_building = threading.Event()


def _proven():
    """Proven managers (top 10k now + a repeat record), rebuilt every 3h in the background; None until the first build."""
    hit = _cache.get("proven")
    if hit and time.time() - hit[0] < 3 * 3600:
        return hit[1]
    if not _proven_building.is_set():
        _proven_building.set()

        def run():
            try:
                _cache["proven"] = (time.time(), proven.build(data.bootstrap()))
            except Exception as e:
                print("[proven] build failed:", e, flush=True)
            finally:
                _proven_building.clear()
        threading.Thread(target=run, daemon=True).start()
    return hit[1] if hit else None


@app.get("/api/proven")
def proven_view():
    p = _proven()
    if p is None:
        return jsonify({"ready": False, "message": "Screening the top 10k for proven managers (about 2 minutes the first time)…"})
    return jsonify({"ready": True, **p})


def _diff_players(comp, m):
    """Differential mode: value each player by the ground they'd gain on the top 1k, i.e. projected points
    discounted by how many top managers already have them (captaincy counts double in effective ownership).
    Follow-the-proven mode (FPL): the opposite nudge, towards what proven managers own and are buying."""
    if comp == "fpl" and request.args.get("follow") == "1" and request.args.get("diff") != "1":
        P = _proven()
        S = (P or {}).get("summary")
        if not S:
            g.follow_pending = True
            return None
        own, tin, tout = S["own_map"], S["in_map"], S["out_map"]
        get = lambda mp, i: float(mp.get(i, mp.get(str(i), 0)))
        out = []
        for p in m["players"]:
            f = 1 + FOLLOW_OWN * get(own, p["id"]) / 100 + FOLLOW_MOVE * (get(tin, p["id"]) - get(tout, p["id"])) / 100
            out.append({**p, "xp": [round(x * f, 3) for x in p["xp"]]})
        return out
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


# ------------------------------------------------------------------ GW recap, similar players, Ask XPERT
def _league_id():
    cfg = _config()
    lid = request.args.get("league", type=int) or (int(cfg["leagueId"]) if str(cfg.get("leagueId", "")).isdigit() else None)
    return lid


@app.get("/api/recap")
def recap_view():
    lid = _league_id()
    if not lid:
        return jsonify({"error": "Load a mini-league first (Mini-League tab)."}), 400
    entry = request.args.get("entry", type=int) or (int(_config()["teamId"]) if str(_config().get("teamId", "")).isdigit() else None)
    gw = request.args.get("gw", type=int)
    try:
        r = _cached(f"recap_{lid}_{entry}_{gw}_{current_user()}", 120, lambda: recap.build(lid, entry, gw, current_user()))
    except Exception as e:
        return jsonify({"error": f"Could not build the recap: {e}"}), 400
    return jsonify(r), (400 if r.get("error") else 200)


def _similar_index(m):
    return _cached(f"similar_{id(m)}", 30 * 60, lambda: similar.build(m["players"]))


@app.get("/api/similar")
def similar_view():
    m = get_model(*params())
    pid = request.args.get("id", type=int)
    r = similar.similar(m, _similar_index(m), pid, request.args.get("scope", "same") == "same",
                        request.args.get("max_price", type=float), n=15)
    return jsonify(r), (400 if r.get("error") else 200)


def _predictions():
    return _cached("predictions", 10 * 60, lambda: predict.build(get_model(6, 0.9)))


@app.get("/api/predictions")
def predictions_view():
    try:
        return jsonify({**_predictions(), "record": predict.record()})
    except Exception as e:
        return jsonify({"error": f"Predictions failed: {e}"}), 400


@app.post("/api/chat")
def chat_view():
    from fpl import chat
    email = current_user()
    body = request.get_json(force=True) or {}
    cfg = _config()
    team_id = int(cfg["teamId"]) if str(cfg.get("teamId", "")).isdigit() else None
    lid = int(cfg["leagueId"]) if str(cfg.get("leagueId", "")).isdigit() else None
    model_ = lambda: get_model(6, 0.9)

    def my_team():
        if not team_id:
            return None
        return _cached(f"chat_team_{team_id}", 15 * 60,
                       lambda: team.analyse(team_id, model_(), None, 4, max_k=3))

    ctx = {
        "model": model_, "team": my_team,
        "similar": lambda pid, same, mx: similar.similar(model_(), _similar_index(model_()), pid, same, mx),
        "recap": lambda gw: recap.build(lid, team_id, gw, email) if lid else None,
        "chips": lambda: _chip_plan(team_id) if team_id else None,
        "player_history": lambda pid: history.player_history(pid),
        "leaders": lambda season, pos, sort, limit, mx: history.season_leaders(season, model_()["season"], pos, sort, limit, mx),
        "my_history": lambda: history.my_history(team_id) if team_id else None,
        "archive_player": lambda season, text: history.archive_player(season, text, model_()["season"]),
        "predictions": _predictions, "prediction_record": predict.record,
    }
    question = next((m.get("content") for m in reversed(body.get("messages") or []) if m.get("role") == "user"), "") or ""
    try:
        quick = chat.quick_answer(str(question), ctx)
    except Exception as e:
        print("[chat] quick answer failed:", repr(e), flush=True)
        quick = None
    if quick:
        return jsonify({"answer": quick})
    return jsonify({"answer": "I can't answer that one yet. " + chat.HELP})


@app.get("/api/managers")
def manager_profiles():
    return jsonify(_cached("managers", 6 * 3600, lambda: managers.build(data.bootstrap())))


def _chip_plan(entry_id, ft=None, lid=None):
    """The Chips tab's plan, cached for 30 minutes so the assistant can reuse it."""
    def build():
        boot = data.bootstrap()
        nxt = next((e["id"] for e in boot["events"] if e["is_next"]), 38)
        window_end = min([c["stop_event"] for c in boot["chips"] if c["start_event"] <= nxt <= c["stop_event"]] or [nxt])
        horizon = max(1, min(window_end - nxt + 1 + chips.WC_SPAN - 1, 16, 39 - nxt))
        m = get_model(horizon, 1.0)
        t = team.analyse(entry_id, m, ft, 4, with_scenarios=False)
        lg = rivals.analyse(lid, entry_id, m) if lid else None
        return chips.plan(m, t, lg)
    return _cached(f"chips_{entry_id}_{ft}_{lid}", 30 * 60, build)


@app.get("/api/chips/<int:entry_id>")
def chip_plan(entry_id):
    try:
        ft = request.args.get("ft")
        return jsonify(_chip_plan(entry_id, int(ft) if ft not in (None, "") else None, request.args.get("league", type=int)))
    except Exception as e:
        return jsonify({"error": f"Chip planner failed: {e}"}), 400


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
    def build():
        m = ucl_model.build(horizon, decay)
        try:
            if m["gws"] and m.get("next_deadline"):
                tracker.snapshot_model("ucl", m["gws"][0], m["next_deadline"], m["players"])
        except Exception as e:
            print("[track] ucl snapshot failed:", e, flush=True)
        return m

    return _cached(("ucl", horizon, decay), 30 * 60, build)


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
                               opt_players=_diff_players("ucl", m), max_k=request.args.get("maxk", type=int))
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
        from fpl import wiki
        from fpl.names import TEAM_ALIASES
        y = m["season"]
        names = {t["id"]: [t["offName"], t["webName"], *TEAM_ALIASES.get(t["webName"], [])] for t in ucl_data.teams()}
        clubs = wiki.season_clubs(f"{y}–{(y + 1) % 100:02d} UEFA Champions League league phase", names)
        meta = {tid: {"name": t["name"], "short_name": t["short"]} for tid, t in m["teams"].items()}
        current = {}
        for p in m["players"]:
            current.setdefault(p["team"], []).append({"id": p["id"], "web_name": p["name"], "element_type": p["pos_id"],
                                                      "total_points": p["total_points"], "now_cost": p["now_cost"]})
        return managers.build(data.bootstrap(), ctx={"clubs": clubs, "meta": meta, "current": current})
    try:
        return jsonify(_cached("ucl_managers", 6 * 3600, build))
    except Exception as e:
        return jsonify({"error": f"Manager profiles failed: {e}"}), 400


@app.get("/api/ucl/predictions")
def ucl_predictions():
    from ucl import predict as ucl_predict
    try:
        m = get_ucl_model(*_ucl_params())
        return jsonify({**_cached(f"ucl_pred_{id(m)}", 10 * 60, lambda: ucl_predict.build(m)), "record": ucl_predict.record()})
    except Exception as e:
        return jsonify({"error": f"UCL predictions failed: {e}"}), 400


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
    """Points per player for a finished matchday. UEFA gives no per-matchday minutes; appearing always earns a point,
    so a non-zero score marks who played (all that evaluate() needs)."""
    return {str(pid): {"points": pts, "minutes": 90 if pts else 0} for pid, pts in ucl_data.final_points(md).items()}


def ucl_track_job():
    from ucl import model as ucl_model_mod, predict as ucl_predict, ratings as ucl_ratings
    for md in ucl_predict.evaluate():
        print(f"[track] scored UCL match predictions MD{md}", flush=True)
    # re-tune team strength by cross-validation once new matches have finished (no-op otherwise)
    try:
        fx = ucl_data.fixtures()
        games = ucl_ratings.finished(fx)
        st = ucl_ratings.load()
        if games and (not st["history"] or st["history"][-1]["matches"] != len(games)):
            teams = ucl_data.teams()
            dom = ucl_model_mod.domestic_form(teams, datetime.now(timezone.utc))
            st = ucl_ratings.tune(teams, dom, games)
            h = st["history"][-1]
            print(f"[track] UCL strength re-tuned on {h['matches']} matches: log-loss {h['logloss']} "
                  f"(pots only {h['pots_only']}, kept previous: {h['kept']})", flush=True)
            _cache.pop(("ucl", 6, 0.9), None)
    except Exception as e:
        print("[track] UCL re-tune failed:", repr(e), flush=True)
    cur = ucl_data.constraints()["matchdayId"]
    # matchdays scored before Dec 2026 were all saved as 0 points: score those again
    done = {e["gw"] for e in tracker.summary("ucl")["evaluated"] if e["actual_total"]}
    for md in tracker.summary("ucl")["snapshots"]:
        if md < cur and md not in done:
            tracker.evaluate("ucl", md, _ucl_actuals(md))
            print(f"[track] evaluated UCL MD{md}", flush=True)
            _cache.pop(("ucl", 6, 0.9), None)  # rebuild with the new calibration
    get_ucl_model(6, 0.9)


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
            _predictions()  # saves this round's match predictions before kickoff
            try:  # same for the Champions League
                from ucl import predict as ucl_predict
                ucl_predict.build(get_ucl_model(6, 0.9))
            except Exception as e:
                print("[track] UCL predictions not saved:", repr(e), flush=True)
            _proven()       # keeps the proven-managers screen warm
            for gw in predict.evaluate(data.fixtures()):
                print(f"[track] scored match predictions GW{gw}", flush=True)
                _cache.pop("predictions", None)  # recalibrate with the new results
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
def get_f1_model():
    return _cached("f1_model", 30 * 60, _build_f1_model)


def _build_f1_model():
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


# ------------------------------------------------------------------ Cricket
def _cricket():
    from cricket import live as c_live, model as c_model, predict as c_predict, tournament as c_tour, db as c_db
    return c_live, c_model, c_predict, c_tour, c_db


@app.get("/api/cricket/matches")
def cricket_matches():
    c_live, c_model, c_predict, c_tour, c_db = _cricket()
    try:
        ms = c_live.panel()
    except Exception as e:
        return jsonify({"error": f"Live scores unavailable: {e}"}), 503
    c = c_db.conn()
    for m in ms:
        row = c.execute("SELECT state, prediction, ts FROM live WHERE event_id=? ORDER BY ts DESC LIMIT 1", (m["event_id"],)).fetchone()
        m["prediction"] = json.loads(row["prediction"]) if row else None
        m["predicted_at"] = row["ts"] if row else None
        pre = c.execute("SELECT prediction FROM live WHERE event_id=? AND state='pre' ORDER BY ts DESC LIMIT 1", (m["event_id"],)).fetchone()
        m["pre_match"] = json.loads(pre["prediction"]) if pre else None
    order = {"in": 0, "pre": 1, "post": 2}
    ms.sort(key=lambda m: (order.get(m["state"], 3), m["date"] or ""))
    return jsonify({"matches": ms, "status": c_live.status()})


@app.get("/api/cricket/match/<league_id>/<event_id>")
def cricket_match(league_id, event_id):
    c_live, c_model, c_predict, c_tour, c_db = _cricket()
    try:
        p = c_live.parse(c_live.summary(league_id, event_id, ttl=30))
    except Exception as e:
        return jsonify({"error": f"Couldn't load the match: {e}"}), 503
    if not p:
        return jsonify({"error": "This match isn't in a format XPERT models."}), 400
    c = c_db.conn()
    rows = c.execute("SELECT ts, state, innings, overs, runs, wickets, target, prediction FROM live WHERE event_id=? ORDER BY ts",
                     (event_id,)).fetchall()
    hist, pre = [], None
    for r in rows:
        pr = json.loads(r["prediction"] or "{}")
        if r["state"] == "pre":
            pre = pr
        else:
            hist.append({"ts": r["ts"], "innings": r["innings"], "overs": r["overs"], "runs": r["runs"], "wickets": r["wickets"],
                         "team1_win": pr.get("team1_win"), "draw": pr.get("draw"), "projected": pr.get("projected")})
    now = None
    if p["state"] and p["status_state"] == "in":
        now = c_predict.in_play(p["state"])
    elif p["status_state"] == "pre":
        t = [x["key"] for x in p["card"]["teams"]]
        if len(t) == 2:
            now = {"pre_match": c_predict.pre_match(t[0], t[1], p["fmt"], xi=(p["state"] or {}).get("xi") if p["state"] else None,
                                                      venue=p.get("venue")),
                   "team1": t[0], "team2": t[1]}
    return jsonify({"card": p["card"], "fmt": p["fmt"], "team1": p["team1"], "team2": p["team2"], "winner": p["winner"],
                    "league_logo": None,
                    "state": {k: v for k, v in (p["state"] or {}).items() if k != "xi"}, "now": now,
                    "history": hist, "pre_match": pre})


@app.get("/api/cricket/tournaments")
def cricket_tournaments():
    c_live, c_model, c_predict, c_tour, c_db = _cricket()
    try:
        return jsonify({"competitions": c_tour.ongoing()})
    except Exception as e:
        return jsonify({"error": f"Tournament predictions failed: {e}"}), 503


@app.get("/api/cricket/record")
def cricket_record():
    c_live, c_model, c_predict, c_tour, c_db = _cricket()
    c = c_db.conn()
    full = ("Afghanistan", "Australia", "Bangladesh", "England", "India", "Ireland", "New Zealand", "Pakistan",
            "South Africa", "Sri Lanka", "West Indies", "Zimbabwe")
    q = ",".join("?" * len(full))
    league_teams = [r[0] for r in c.execute("SELECT DISTINCT team1 FROM matches WHERE team_type='club' AND start_date >= date('now', '-2 years')")]
    lq = ",".join("?" * len(league_teams)) or "''"
    teams = {}
    for fmt, label in (("Test", "Test"), ("ODI", "ODI"), ("T20", "T20I")):
        teams[label] = [dict(r) for r in c.execute(
            f"SELECT team, rating, matches FROM ratings WHERE fmt=? AND team IN ({q}) ORDER BY rating DESC", (fmt, *full))]
    teams["T20 leagues"] = [dict(r) for r in c.execute(
        f"SELECT team, rating, matches FROM ratings WHERE fmt='T20' AND team IN ({lq}) ORDER BY rating DESC LIMIT 15", league_teams)]
    # player_ratings.team is only where a player last appeared in a side's latest XI (blank if he was rested), so
    # pick candidates first, then scope them by country (full members) or franchise (main leagues)
    full_set, league_set = set(full), set(league_teams)
    players = {}
    cand = {}
    for fmt in ("Test", "ODI", "T20"):
        for kind in ("bat", "bowl"):
            cand[(fmt, kind)] = [dict(r) for r in c.execute(
                f"SELECT player_id, name, team, {kind}, {kind}_balls, last_date FROM player_ratings WHERE fmt=? "
                f"AND {kind}_balls >= 150 AND last_date >= date('now', '-1 year') ORDER BY {kind} DESC LIMIT 1500", (fmt,))]
    pids = sorted({p["player_id"] for v in cand.values() for p in v})
    side = {}
    for i in range(0, len(pids), 500):
        chunk = pids[i:i + 500]
        for r in c.execute(f"""SELECT l.player_id, m.team_type, l.team, max(m.start_date) AS d FROM lineups l
                               JOIN matches m ON m.id = l.match_id WHERE l.player_id IN ({",".join("?" * len(chunk))})
                               GROUP BY l.player_id, m.team_type""", chunk):
            side.setdefault(r["player_id"], {})["national" if r["team_type"] == "international" else "club"] = r["team"]
    for (fmt, kind), rows in cand.items():
        keep = []
        for p in rows:
            p.update(side.get(p.pop("player_id"), {}))
            if p.get("national") in full_set or (fmt == "T20" and p.get("club") in league_set):
                keep.append(p)
        players.setdefault(fmt, {})[kind] = keep[:10]
    from cricket import logos as c_logos
    names = {t["team"] for rows in teams.values() for t in rows} | {p.get("national") or p["team"] for f in players.values()
                                                                    for k in f.values() for p in k if p.get("national") or p.get("team")}
    return jsonify({"live": c_live.record(), "backtest": c_db.get_meta("model_metrics"), "status": c_live.status(),
                    "teams": teams, "players": players, "logos": c_logos.table(names)})


@app.get("/api/cricket/teams")
def cricket_teams():
    c_live, c_model, c_predict, c_tour, c_db = _cricket()
    fmt = request.args.get("fmt", "T20")
    rows = c_db.conn().execute("SELECT team FROM ratings WHERE fmt=? AND matches >= 5 ORDER BY team", (fmt,)).fetchall()
    venues = c_db.conn().execute("SELECT venue FROM matches WHERE fmt=? AND venue IS NOT NULL GROUP BY venue HAVING count(*) >= 3 "
                                 "ORDER BY count(*) DESC LIMIT 400", (fmt,)).fetchall()
    return jsonify({"teams": [r[0] for r in rows], "venues": sorted(r[0] for r in venues)})


@app.post("/api/cricket/whatif")
def cricket_whatif():
    c_live, c_model, c_predict, c_tour, c_db = _cricket()
    b = request.get_json(force=True) or {}
    fmt = b.get("fmt", "T20")
    bat, bowl = b.get("batting"), b.get("bowling")
    if not bat or not bowl or bat == bowl:
        return jsonify({"error": "Pick two different teams."}), 400
    try:
        overs = float(b.get("overs") or 0)
        balls = int(overs) * 6 + int(round((overs - int(overs)) * 10))
        inn = int(b.get("innings") or 1)
        club = fmt == "T20" and c_db.conn().execute("SELECT 1 FROM matches WHERE team_type='club' AND (team1=? OR team2=?) LIMIT 1",
                                                      (bat, bat)).fetchone() is not None
        if balls == 0 and inn == 1 and not b.get("runs"):
            return jsonify({"pre_match": c_predict.pre_match(bat, bowl, fmt, venue=b.get("venue")), "team1": bat, "team2": bowl})
        s = {"fmt": fmt, "gender": "male", "club": club, "team1": bat if inn in (1, 3) else bowl,
             "team2": bowl if inn in (1, 3) else bat, "batting": bat, "bowling": bowl, "venue": b.get("venue"),
             "innings": inn, "runs": int(b.get("runs") or 0), "wickets": int(b.get("wickets") or 0), "balls": balls}
        if fmt != "Test" and inn == 2:
            s["target"] = int(b.get("target") or 0) or None
        if fmt == "Test":
            s["lead"] = int(b.get("lead") or 0)
            s["match_balls"] = int(float(b.get("match_overs") or overs) * 6)
        return jsonify({"in_play": c_predict.in_play(s)})
    except (TypeError, ValueError) as e:
        return jsonify({"error": f"Check the numbers: {e}"}), 400


# ------------------------------------------------------------------ International football
_intl = {"building": threading.Event(), "error": None}


def _intl_engine(wait=False):
    """The international model (results + squad value + player form). Built in the background; None until ready."""
    from intl import engine
    hit = engine._cache.get("engine")
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    if not _intl["building"].is_set():
        _intl["building"].set()

        def run():
            try:
                engine.build(force=bool(hit))
                engine._cache.pop("comps", None)
                _intl["error"] = None
            except Exception as e:
                _intl["error"] = str(e)
                print("[intl] build failed:", e, flush=True)
            finally:
                _intl["building"].clear()
        t = threading.Thread(target=run, daemon=True)
        t.start()
        if wait:
            t.join()
            return (engine._cache.get("engine") or (0, None))[1]
    return hit[1] if hit else None


def _intl_wait():
    return jsonify({"ready": False, "message": "Building the international model (results since 2018, every squad and "
                                                "player's recent form) - a few minutes the first time.", "error": _intl["error"]})


@app.get("/api/intl/overview")
def intl_overview():
    from intl import engine
    E = _intl_engine()
    if E is None:
        return _intl_wait()
    try:
        return jsonify({"ready": True, "competitions": engine.competitions(E), "built": E["built"],
                        "params": E["params"], "data_to": str(E["results"].date.max().date()),
                        "squads": len(E["feats"]), "squads_to": E["squads_to"]})
    except Exception as e:
        return jsonify({"error": f"Simulation failed: {e}"}), 500


@app.get("/api/intl/rankings")
def intl_rankings():
    from intl import engine
    E = _intl_engine()
    if E is None:
        return _intl_wait()
    return jsonify({"ready": True, "rankings": engine.rankings(E), "params": E["params"]})


@app.get("/api/intl/teams")
def intl_teams():
    E = _intl_engine()
    if E is None:
        return _intl_wait()
    R = E["R"]
    teams = sorted(t for t in R["teams"] if R["n_eff"][R["idx"][t]] >= 4)
    return jsonify({"ready": True, "teams": teams})


@app.get("/api/intl/predict")
def intl_predict():
    from intl import engine, data as idata
    E = _intl_engine()
    if E is None:
        return _intl_wait()
    home, away = idata.canon(request.args.get("home", "")), idata.canon(request.args.get("away", ""))
    if not home or not away or home == away:
        return jsonify({"error": "Pick two different nations."}), 400
    neutral = request.args.get("neutral", "1") == "1"
    venue = idata.canon(request.args.get("venue", "")) or None
    p = engine.predict(E, home, away, neutral, venue if neutral else None)
    from intl import geo as igeo
    side = lambda t: {**engine.strength(E, t), "flag": igeo.flag(t, 80), "in_form": [{k: x[k] for k in ("name", "club", "rating", "matches", "goals", "assists", "position", "last5")}
                                                           for x in (E["feats"].get(t, {}).get("players") or [])[:8]],
                      "squad_value": E["feats"].get(t, {}).get("total_value"),
                      "form": E["feats"].get(t, {}).get("form")}
    res = E["results"]
    h2h = res[((res.home_team == home) & (res.away_team == away)) | ((res.home_team == away) & (res.away_team == home))].tail(8)
    return jsonify({"ready": True, "prediction": p, "home": side(home), "away": side(away),
                    "h2h": [{"date": str(r.date.date()), "home": r.home_team, "away": r.away_team, "score": f"{r.home_score}-{r.away_score}",
                             "tournament": r.tournament} for r in h2h.itertuples()][::-1]})


@app.get("/api/intl/history")
def intl_history():
    from intl import history
    try:
        return jsonify(history.run())
    except Exception as e:
        return jsonify({"error": f"Replays failed: {e}"}), 500


@app.get("/api/intl/record")
def intl_record():
    from intl import engine
    E = _intl_engine()
    return jsonify({"ready": E is not None, "backtest": engine._load_backtest(), "live": engine.record(),
                    "params": E["params"] if E else None})


if __name__ == "__main__":
    from waitress import serve
    threading.Thread(target=track_job, daemon=True).start()
    def intl_job():
        """Keep the international model and tournament odds fresh (and predictions saved before kickoff)."""
        from intl import engine
        time.sleep(90)
        while True:
            try:
                E = _intl_engine(wait=True)
                if E:
                    engine.competitions(E)
                from intl import history as ihist
                ihist.run()   # past-tournament replays (recomputed weekly)
            except Exception as e:
                print("[intl] refresh failed:", e, flush=True)
            time.sleep(6 * 3600)
    threading.Thread(target=intl_job, daemon=True).start()
    if os.environ.get("CRICKET", "1") == "1":
        try:
            from cricket import live as _c_live
            _c_live.start()   # polls live matches every minute; refreshes history + retrains weekly
        except Exception as e:
            print("[cricket] worker failed to start:", e, flush=True)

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
