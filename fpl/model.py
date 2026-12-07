"""Expected-points model.

For every player and every upcoming gameweek we estimate expected FPL points from:
  * minutes model     - recent starts / 60+ mins / availability flags (injury, suspension, doubts)
  * attacking rates   - xG/90, xA/90 (this season blended with last season and a positional prior)
  * fixture strength  - team attack/defence ratings built from Understat xG + actual goals
  * clean sheets, goals conceded, saves, defensive contributions, bonus, cards
Scoring values are read live from the FPL game config so rule changes are picked up automatically.
"""
import difflib
import math
import unicodedata
from datetime import datetime, timedelta, timezone

from . import cups, data, fotmob, injury, prices, tracker, workload

POS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
DEFCON_THRESHOLD = {"GKP": None, "DEF": 10, "MID": 12, "FWD": 12}
HOME, AWAY = 1.10, 0.90
PRIOR_GAMES = 6          # how many games' worth of weight last season's team ratings carry
PRIOR_PLAYER_MINS = 900  # cap on last-season minutes used as pseudo-observations for player rates
POS_PRIOR_MINS = 270     # pseudo-minutes of positional average (stops tiny samples exploding)

US_ALIASES = {
    "Man City": "Manchester City", "Man Utd": "Manchester United", "Newcastle": "Newcastle United",
    "Nott'm Forest": "Nottingham Forest", "Spurs": "Tottenham", "Wolves": "Wolverhampton Wanderers",
    "Leeds": "Leeds", "Brighton": "Brighton", "West Ham": "West Ham", "Sheffield Utd": "Sheffield United",
}


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace("-", " ").replace("'", "").split())


def poisson_pmf(k, lam):
    return math.exp(-lam) * lam ** k / math.factorial(k)


def poisson_sf(k, lam):
    """P(X >= k)."""
    if lam <= 0:
        return 0.0
    return max(0.0, 1.0 - sum(poisson_pmf(i, lam) for i in range(k)))


def expected_floor_div(lam, d, kmax=15):
    """E[floor(X/d)] for X ~ Poisson(lam)."""
    return sum((k // d) * poisson_pmf(k, lam) for k in range(kmax))


# --------------------------------------------------------------------------- team ratings

def _match_understat_titles(fpl_teams, titles):
    out = {}
    for t in fpl_teams:
        want = US_ALIASES.get(t["name"], t["name"])
        if want in titles:
            out[t["id"]] = want
            continue
        hit = difflib.get_close_matches(want, titles, n=1, cutoff=0.6)
        if hit:
            out[t["id"]] = hit[0]
    return out


def _season_team_rates(us):
    """{title: (games, scored_per_game, conceded_per_game)} blending xG (70%) with real goals (30%)."""
    rates = {}
    for t in (us.get("teams") or {}).values():
        h = t["history"]
        if not h:
            continue
        n = len(h)
        f = sum(0.7 * float(m["npxG"]) + 0.3 * m["scored"] for m in h) / n
        a = sum(0.7 * float(m["npxGA"]) + 0.3 * m["missed"] for m in h) / n
        rates[t["title"]] = (n, f, a)
    return rates


def _fpl_team_rates(boot, fixtures_list, summaries):
    """{team id: (games, scored, conceded per game)} from the official FPL data: each match's team xG is the sum of its
    players' expected goals there (FPL's xG, penalties included), blended 70/30 with real goals as with Understat."""
    team_of = {e["id"]: e["team"] for e in boot["elements"]}
    xg = {}
    for pid, s in summaries.items():
        for h in (s or {}).get("history", []):
            key = (h["fixture"], team_of.get(pid))
            xg[key] = xg.get(key, 0.0) + float(h.get("expected_goals") or 0)
    agg = {}
    for f in fixtures_list:
        if not f["finished"]:
            continue
        h, a = f["team_h"], f["team_a"]
        xh, xa = xg.get((f["id"], h)), xg.get((f["id"], a))
        for tid, gf, ga, xf, xa_ in ((h, f["team_h_score"], f["team_a_score"], xh, xa), (a, f["team_a_score"], f["team_h_score"], xa, xh)):
            g = agg.setdefault(tid, [0, 0.0, 0.0])
            g[0] += 1
            g[1] += gf if xf is None else 0.7 * xf + 0.3 * gf
            g[2] += ga if xa_ is None else 0.7 * xa_ + 0.3 * ga
    return {tid: (n, f / n, a / n) for tid, (n, f, a) in agg.items() if n}


def team_ratings(boot, fixtures_list, season, summaries=None):
    teams = boot["teams"]
    cur = _season_team_rates(data.understat_league(season))
    prev = _season_team_rates(data.understat_league(season - 1))
    source = "understat"

    if not cur:  # Understat down: the official FPL xG of every match this season (real goals only as a last resort)
        source = "fpl-xg" if summaries else "fpl-goals"
        cur_by_id = _fpl_team_rates(boot, fixtures_list, summaries or {})
    else:
        m = _match_understat_titles(teams, list(cur))
        cur_by_id = {tid: cur[title] for tid, title in m.items()}
    pm = _match_understat_titles(teams, list(prev)) if prev else {}
    prev_by_id = {tid: prev[title] for tid, title in pm.items()}

    vals = [v[1] for v in cur_by_id.values()] + [v[1] for v in prev_by_id.values()]
    mu = sum(vals) / len(vals) if vals else 1.35
    prev_mu = (sum(v[1] for v in prev_by_id.values()) / len(prev_by_id)) if prev_by_id else mu

    ratings = {}
    for t in teams:
        tid = t["id"]
        if tid in prev_by_id:
            _, pf, pa = prev_by_id[tid]
            # regress last season 25% towards average (summer squad churn)
            p_att = 0.75 * (pf / prev_mu) + 0.25
            p_def = 0.75 * (pa / prev_mu) + 0.25
        else:  # promoted / unknown: assume a weak side
            p_att, p_def = 0.78, 1.28
        n, cf, ca = cur_by_id.get(tid, (0, mu, mu))
        att = (PRIOR_GAMES * p_att + n * cf / mu) / (PRIOR_GAMES + n)
        dfn = (PRIOR_GAMES * p_def + n * ca / mu) / (PRIOR_GAMES + n)
        ratings[tid] = {"att": att, "def": dfn, "games": n}
    return {"mu": mu, "teams": ratings, "source": source}


FDR_CUTS = (1.25, 1.08, 0.93, 0.80)  # multiplier vs the team's average -> 1 (easiest) .. 5 (hardest)


def fdr(mult):
    for i, cut in enumerate(FDR_CUTS):
        if mult >= cut:
            return i + 1
    return 5


def team_splits(boot, season, per_side=19, recent=5):
    """Home vs away xG for/against over each team's last `per_side` home and away league matches
    (spanning last season where needed), plus recent-form trend: last `recent` matches vs the 15 before."""
    hist = {}
    for s in (season - 1, season):
        us = data.understat_league(s)
        titles = _match_understat_titles(boot["teams"], [t["title"] for t in (us.get("teams") or {}).values()])
        by_title = {t["title"]: t["history"] for t in (us.get("teams") or {}).values()}
        for tid, title in titles.items():
            hist.setdefault(tid, []).extend(by_title.get(title, []))
    out = []
    for t in boot["teams"]:
        h = sorted(hist.get(t["id"], []), key=lambda m: m["date"])
        if len(h) < 6:
            continue
        home = [m for m in h if m["h_a"] == "h"][-per_side:]
        away = [m for m in h if m["h_a"] == "a"][-per_side:]
        avg = lambda ms, k: round(sum(float(m[k]) for m in ms) / len(ms), 2) if ms else None
        last, before = h[-recent:], h[-recent - 15:-recent]
        xgd = lambda ms: sum(float(m["npxG"]) - float(m["npxGA"]) for m in ms) / len(ms) if ms else 0
        out.append({
            "team": t["short_name"], "name": t["name"],
            "home_xg": avg(home, "xG"), "away_xg": avg(away, "xG"),
            "home_xga": avg(home, "xGA"), "away_xga": avg(away, "xGA"),
            "home_pts": avg(home, "pts"), "away_pts": avg(away, "pts"),
            "n_home": len(home), "n_away": len(away),
            "xgd_recent": round(xgd(last), 2), "xgd_before": round(xgd(before), 2),
            "trend": round(xgd(last) - xgd(before), 2),
        })
    return out


# --------------------------------------------------------------------------- fixtures

def upcoming_fixtures(boot, fixtures_list, ratings, horizon):
    """Returns (gws, fx) where fx[team_id][gw] = list of fixture dicts with expected goals for/against."""
    next_ev = next((e for e in boot["events"] if e["is_next"]), None)
    if next_ev is None:
        return [], {}
    start = next_ev["id"]
    gws = [g for g in range(start, start + horizon) if g <= 38]
    mu, R = ratings["mu"], ratings["teams"]
    fx = {t["id"]: {g: [] for g in gws} for t in boot["teams"]}
    for f in fixtures_list:
        if f["event"] not in gws:
            continue
        h, a = f["team_h"], f["team_a"]
        lam_h = mu * R[h]["att"] * R[a]["def"] * HOME
        lam_a = mu * R[a]["att"] * R[h]["def"] * AWAY
        ko = datetime.fromisoformat(f["kickoff_time"].replace("Z", "+00:00")) if f.get("kickoff_time") else None
        fx[h][f["event"]].append({"opp": a, "home": True, "gf": lam_h, "ga": lam_a, "fdr": f["team_h_difficulty"], "kickoff": ko})
        fx[a][f["event"]].append({"opp": h, "home": False, "gf": lam_a, "ga": lam_h, "fdr": f["team_a_difficulty"], "kickoff": ko})
    return gws, fx


# --------------------------------------------------------------------------- player rates

def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _last_season(summary, season_name):
    for row in (summary or {}).get("history_past", []):
        if row.get("season_name") == season_name:
            return row
    return None


def _minutes_model(el, summary, last):
    """Expected minutes, P(appear), P(60+) for a normal fixture, from recent appearances."""
    hist = [h for h in (summary or {}).get("history", [])][-6:]
    if hist:
        w = [0.6 ** (len(hist) - 1 - i) for i in range(len(hist))]  # recency-weighted
        W = sum(w)
        exp_m = sum(wi * h["minutes"] for wi, h in zip(w, hist)) / W
        p_play = sum(wi * (h["minutes"] > 0) for wi, h in zip(w, hist)) / W
        p60 = sum(wi * (h["minutes"] >= 60) for wi, h in zip(w, hist)) / W
        n = len(hist)
    else:
        exp_m = p_play = p60 = 0.0
        n = 0
    if n < 3:  # new signing / early season: lean on last season's minutes share
        if last and _f(last.get("minutes")) > 0:
            share = min(1.0, _f(last["minutes"]) / (34 * 90))
        else:
            share = 0.35 if el["now_cost"] >= 55 else 0.15
        k = 3 - n
        exp_m = (exp_m * n + 90 * share * k) / 3
        p_play = (p_play * n + min(1, share * 1.3) * k) / 3
        p60 = (p60 * n + share * k) / 3
    return exp_m, p_play, p60


def _start_prob(summary, exp_m):
    """Recency-weighted share of recent PL matches started (falls back to expected minutes)."""
    hist = (summary or {}).get("history", [])[-6:]
    if len(hist) >= 2:
        w = [0.6 ** (len(hist) - 1 - i) for i in range(len(hist))]
        return sum(wi * (h.get("starts", 1 if h["minutes"] >= 60 else 0) > 0) for wi, h in zip(w, hist)) / sum(w)
    return min(1.0, exp_m / 85)


def _availability(el, offset):
    """Multiplier on minutes for the gameweek `offset` steps ahead (0 = next GW)."""
    status = el["status"]
    if status == "u":  # left the club / unavailable for the season
        return 0.0
    chance = el.get("chance_of_playing_next_round")
    if status == "a" and chance is None:
        return 1.0
    if chance is None:
        chance = {"d": 50, "i": 0, "s": 0, "n": 0}.get(status, 100)
    c = chance / 100
    return min(1.0, c + (1 - c) * offset / 3)  # assume recovery over ~3 gameweeks


def _match_understat_players(boot, us_players, team_titles):
    by_team = {}
    for p in us_players:
        for title in p["team_title"].split(","):
            by_team.setdefault(title.strip(), []).append(p)
    out = {}
    for el in boot["elements"]:
        pool = by_team.get(team_titles.get(el["team"]), [])
        if not pool:
            continue
        full = norm(f'{el["first_name"]} {el["second_name"]}')
        web = norm(el["web_name"])
        names = {norm(p["player_name"]): p for p in pool}
        hit = difflib.get_close_matches(full, list(names), n=1, cutoff=0.72)
        if not hit:
            cands = [n for n in names if web and web in n.split() or n.endswith(" " + web) or n == web]
            hit = cands[:1] if len(cands) == 1 else []
        if hit:
            out[el["id"]] = names[hit[0]]
    return out


def build(horizon=6, decay=0.9):
    boot = data.bootstrap()
    fixtures_list = data.fixtures()
    scoring = boot["game_config"]["scoring"]
    season = datetime.fromisoformat(boot["events"][0]["deadline_time"].replace("Z", "+00:00")).year
    last_season_name = f"{season - 1}/{str(season)[2:]}"

    summaries = data.element_summaries([e["id"] for e in boot["elements"]])
    ratings = team_ratings(boot, fixtures_list, season, summaries)
    gws, fx = upcoming_fixtures(boot, fixtures_list, ratings, horizon)
    teams = {t["id"]: t for t in boot["teams"]}
    mu, R = ratings["mu"], ratings["teams"]

    us_cur = data.understat_league(season)
    us_titles = _match_understat_titles(boot["teams"], [t["title"] for t in (us_cur.get("teams") or {}).values()])
    us_match = _match_understat_players(boot, us_cur.get("players", []), us_titles) if us_cur else {}

    # ---- all-competition data: FotMob match logs + cup and European fixtures
    now = datetime.now(timezone.utc)
    fm = fotmob.load(boot)
    kicks = [f["kickoff"] for t in fx.values() for fl in t.values() for f in fl if f.get("kickoff")]
    cup_sched, cup_sources = cups.schedule(boot, now - timedelta(days=21), (max(kicks) if kicks else now) + timedelta(days=7))
    # ties without a confirmed day are shown to users but don't count as short rest
    cals = workload.team_calendars(fx, {tid: [f for f in fl if not f["tentative"]] for tid, fl in cup_sched.items()},
                                   fm["teams"], now)
    for tid, by_gw in fx.items():
        for fl in by_gw.values():
            for f in fl:
                f["ctx"] = workload.fixture_context(cals.get(tid, []), f["kickoff"]) if f.get("kickoff") else \
                    {"rest": None, "gap_after": None, "congested": False, "notes": [], "next_comp": None, "next_label": None}
                # difficulty relative to this team's own average (opponent + venue only), 1 easiest .. 5 hardest
                f["att_mult"] = f["gf"] / (mu * R[tid]["att"])
                f["def_mult"] = (mu * R[tid]["def"]) / f["ga"] if f["ga"] else 1.0
                f["fdr_att"], f["fdr_def"] = fdr(f["att_mult"]), fdr(f["def_mult"])
    season_start = datetime.fromisoformat(boot["events"][0]["deadline_time"].replace("Z", "+00:00")) - timedelta(days=21)
    raws = {}
    for eid, v in fm["players"].items():
        try:
            raws[eid] = workload.raw_profile(v, now)
        except Exception:
            pass
    priors = workload.population_priors(list(raws.values()))
    default_min_mult = priors["start_ratio"] * priors["mins_ratio"]
    calib = tracker.calibration("fpl")  # learned from past gameweeks' projected vs actual points
    try:
        inj = injury.analyse(raws, {eid: v["data"] for eid, v in fm["players"].items()}, now)
    except Exception:
        inj = None

    # positional baseline per-90 rates (minute weighted, players with 180+ mins)
    stat_keys = ["expected_goals", "expected_assists", "saves", "defensive_contribution", "bonus", "yellow_cards"]
    pos_rates = {}
    for et in POS:
        pl = [e for e in boot["elements"] if e["element_type"] == et and e["minutes"] >= 180]
        mins = sum(e["minutes"] for e in pl) or 1
        pos_rates[et] = {k: sum(_f(e[k]) for e in pl) / mins * 90 for k in stat_keys}

    players = []
    for el in boot["elements"]:
        pos = POS[el["element_type"]]
        summ = summaries.get(el["id"])
        last = _last_season(summ, last_season_name)
        prior_min = min(_f(last.get("minutes")) if last else 0, PRIOR_PLAYER_MINS) * 0.6
        cur_min = el["minutes"]

        rates = {}
        for k in stat_keys:
            last_rate = (_f(last.get(k)) / _f(last["minutes"]) * 90) if last and _f(last.get("minutes")) > 0 else 0
            num = _f(el[k]) + last_rate * prior_min / 90 + pos_rates[el["element_type"]][k] * POS_PRIOR_MINS / 90
            rates[k] = num / (cur_min + prior_min + POS_PRIOR_MINS) * 90

        exp_m, p_play, p60 = _minutes_model(el, summ, last)
        tid = el["team"]
        team_lam_for = mu * R[tid]["att"]
        team_lam_against = mu * R[tid]["def"]

        wl, flags = None, []
        if el["id"] in raws:
            try:
                raw = raws[el["id"]]
                wl = {**workload.resilience(raw, priors),
                      **workload.season_profile(raw, fm["players"][el["id"]]["member"], season_start, now, None)}
            except Exception:
                wl = None
        role_mult = 1.0
        injury_return = None
        if wl:
            share = wl["pl_start_share"] or 0
            # PL minutes dragged down by an absence, but now starting again in other competitions
            if el["status"] == "a" and wl["fit_recent"] and share >= 0.6 and exp_m < 60:
                exp_m = 0.5 * exp_m + 0.5 * share * 85
                p60 = 0.5 * p60 + 0.5 * share * 0.9
                p_play = max(p_play, min(1.0, share + 0.1))
                flags.append("back fit — starting again across competitions")
            if wl["cup_starts_benched_pl"]:
                flags.append("starts cup/European games but mostly benched in the PL — rotation option")
            if abs(wl["role_shift"]) >= 1 and wl["recent_role"] != wl["usual_role"]:
                role_mult = 1 + 0.08 * max(-1.5, min(1.5, wl["role_shift"]))
                flags.append(f"recently playing {wl['recent_role']} (usually {wl['usual_role']}) — "
                             + ("more advanced role" if wl["role_shift"] > 0 else "deeper role"))
            if wl["injury_text"]:
                flags.append(f"FotMob injury list: expected back {wl['injury_text']}")
            # FPL's flag is official; FotMob's return date only refines the timeline once FPL rules the player out
            fpl_out = el["status"] in ("i", "s", "n") or (el["chance_of_playing_next_round"] is not None
                                                           and el["chance_of_playing_next_round"] <= 25)
            if wl["injury_return"] and fpl_out:
                injury_return = datetime.fromisoformat(wl["injury_return"])
            if wl["intl_matches_10d"]:
                flags.append(f"{wl['intl_mins_10d']} international mins in the last 10 days")
            if wl["pre_matches"] >= 3 and wl["pre_mult"] < priors["pre_ratio"] - 0.08:
                flags.append(f"often rested before midweek cup/European games (started {round((wl['pre_start_rate'] or 0) * 100)}% "
                             f"of those PL matches vs {round((wl['base_start_rate'] or 0) * 100)}% otherwise)")
            if wl["label"] in ("Rotated under heavy load", "Output drops under heavy load", "Thrives under heavy load"):
                flags.append(f"{wl['label'].lower()} (12-month record)")

        ist = None
        if inj and el["id"] in raws:
            try:
                ist = injury.player_state(el["id"], raws[el["id"]], inj, now, el, injury_return)
            except Exception:
                ist = None
        if ist:
            if ist["risk_label"] != "Normal" and exp_m >= 45:
                why = f"workload spike (ACWR {ist['acwr']})" if ist["acwr_band"] in ("high", "spike") else \
                    f"{ist['absences_12m']} absences in 12 months" if ist["absences_12m"] >= 2 else "age/profile"
                flags.append(f"{ist['risk_label'].lower()} injury risk — {why}; x{ist['risk_rr']} league average")
            if ist["state"] == "returning":
                flags.append(f"match {ist['k_next']} back from a {ist['bucket_now']} absence — {ist['speed_label'].lower()}")
            elif ist["state"] == "out":
                flags.append(f"on return: {ist['bucket_now']} absence, {ist['speed_label'].lower()} — minutes ramped up gradually")
        ramp_k = ist["k_next"] if ist and ist["state"] else None
        hazard = ist["hazard_gw"] if ist else 0.0

        xp_by_gw, fixtures_by_gw = [], []
        for i, gw in enumerate(gws):
            avail = _availability(el, i) * (1 - hazard) ** i  # chance of picking up an injury before this GW
            total = 0.0
            fl = []
            for f in fx[tid][gw]:
                a = avail
                if injury_return and f.get("kickoff") and f["kickoff"] < injury_return:
                    a = 0.0
                rm_min, rm_perf = 1.0, 1.0
                if ramp_k is not None and a > 0.3:
                    rm_min, rm_perf = injury.ramp(inj, ist, ramp_k)
                    ramp_k += 1
                ctx = f["ctx"]
                congested = ctx["congested"]
                if i == 0 and wl and f.get("kickoff") and (f["kickoff"] - now).days <= 10 and (
                        wl["intl_mins_10d"] >= 120 or wl["mins_7d"] >= workload.CONGESTED_MINS_7D):
                    congested = True  # heavy international window just before this GW
                mm = (wl["min_mult"] if wl else default_min_mult) if congested else 1.0
                pm = (wl["perf_mult"] if wl else 1.0) if congested else 1.0
                # a cup/European game within 3.5 days AFTER this PL match: does the manager rest this player first?
                pre_flag = bool(ctx.get("next_comp") and ctx["next_comp"] != "PL" and ctx.get("gap_after") is not None
                                and ctx["gap_after"] <= workload.CONGESTED_REST_DAYS)
                if pre_flag:
                    mm *= wl["pre_mult"] if wl else priors["pre_ratio"]
                mm *= rm_min
                m, pp, p6 = exp_m * a * mm, p_play * a * (1 + mm) / 2, p60 * a * mm
                m90 = m / 90
                att_mult = f["gf"] / team_lam_for
                atk = att_mult * pm * role_mult * rm_perf
                pts = pp * scoring["short_play"] + p6 * (scoring["long_play"] - scoring["short_play"])
                pts += scoring["goals_scored"][pos] * rates["expected_goals"] * m90 * atk
                pts += scoring["assists"] * rates["expected_assists"] * m90 * atk
                pts += scoring["clean_sheets"][pos] * p6 * math.exp(-f["ga"])
                if scoring["goals_conceded"][pos]:
                    pts += scoring["goals_conceded"][pos] * expected_floor_div(f["ga"] * m90, 2)
                if pos == "GKP":
                    saves = rates["saves"] * m90 * f["ga"] / team_lam_against
                    pts += scoring["saves"] * expected_floor_div(saves, 3)
                thr = DEFCON_THRESHOLD[pos]
                if thr and scoring["defensive_contribution"].get(pos):
                    pts += scoring["defensive_contribution"][pos] * poisson_sf(thr, rates["defensive_contribution"] * m90)
                pts += rates["bonus"] * m90 * (0.6 + 0.4 * atk)
                pts += scoring["yellow_cards"] * rates["yellow_cards"] * m90
                total += pts
                fl.append({"opp": teams[f["opp"]]["short_name"], "home": f["home"],
                           "att": round(att_mult, 2), "cs": round(math.exp(-f["ga"]), 2), "fdr": f["fdr"],
                           "fdr_att": f["fdr_att"], "fdr_def": f["fdr_def"], "def_mult": round(f["def_mult"], 2),
                           "date": f["kickoff"].strftime("%a %d %b") if f.get("kickoff") else None,
                           "pre_rest": pre_flag,
                           "congested": congested, "min_mult": round(mm, 2), "notes": ctx["notes"],
                           "ramp": round(rm_min, 2) if rm_min < 1 else None,
                           "rest": round(ctx["rest"], 1) if ctx["rest"] is not None else None})
            xp_by_gw.append(round(total, 2))
            fixtures_by_gw.append(fl)

        if calib.get(pos, 1.0) != 1.0:
            xp_by_gw = [round(x * calib[pos], 2) for x in xp_by_gw]
        hist = (summ or {}).get("history", [])
        last4 = hist[-4:]
        us = us_match.get(el["id"])
        us_min = _f(us["time"]) if us else 0
        per90 = (lambda k: round(_f(us[k]) / us_min * 90, 2)) if us and us_min >= 90 else (lambda k: None)
        weighted = sum(x * decay ** i for i, x in enumerate(xp_by_gw))

        players.append({
            "id": el["id"], "name": el["web_name"], "full_name": f'{el["first_name"]} {el["second_name"]}',
            "team": tid, "team_short": teams[tid]["short_name"], "pos": pos, "pos_id": el["element_type"],
            "price": el["now_cost"] / 10, "now_cost": el["now_cost"],
            "own": _f(el["selected_by_percent"]), "status": el["status"], "news": el["news"],
            "chance": el["chance_of_playing_next_round"],
            "total_points": el["total_points"], "form": _f(el["form"]), "ppg": _f(el["points_per_game"]),
            "minutes": cur_min, "starts": el["starts"],
            "goals": el["goals_scored"], "assists": el["assists"],
            "xg": _f(el["expected_goals"]), "xa": _f(el["expected_assists"]), "xgi": _f(el["expected_goal_involvements"]),
            "xgc": _f(el["expected_goals_conceded"]),
            "g_minus_xg": round(el["goals_scored"] - _f(el["expected_goals"]), 2),
            "xg90": round(rates["expected_goals"], 3), "xa90": round(rates["expected_assists"], 3),
            "dc90": round(rates["defensive_contribution"], 2), "saves90": round(rates["saves"], 2),
            "bonus90": round(rates["bonus"], 3),
            "cs": el["clean_sheets"], "bps": el["bps"], "ict": _f(el["ict_index"]),
            "pens": el.get("penalties_order") == 1, "set_pieces": el.get("corners_and_indirect_freekicks_order") == 1,
            "exp_mins": round(exp_m, 1), "p60": round(p60, 2),
            "last4_pts": sum(h["total_points"] for h in last4),
            "last4_xgi": round(sum(_f(h["expected_goal_involvements"]) for h in last4), 2),
            "last4_mins": sum(h["minutes"] for h in last4),
            "shots90": per90("shots"), "kp90": per90("key_passes"),
            "xgchain90": per90("xGChain"), "xgbuildup90": per90("xGBuildup"), "npxg90": per90("npxG"),
            "xp": xp_by_gw, "xp_next": xp_by_gw[0] if xp_by_gw else 0,
            "xp_total": round(sum(xp_by_gw), 2), "xp_weighted": round(weighted, 2),
            "fixtures": fixtures_by_gw,
            "transfers_in_event": el["transfers_in_event"], "transfers_out_event": el["transfers_out_event"],
            "workload": wl, "flags": flags, "role_mult": round(role_mult, 2),
            "p_start": round(_start_prob(summ, exp_m) * _availability(el, 0), 2),
            "price_trend": prices.predict(el),
            "yellows": el["yellow_cards"],
            "home_away": workload.home_away(raws[el["id"]]) if el["id"] in raws else None,
            "next_home": bool(fx[tid][gws[0]]) and fx[tid][gws[0]][0]["home"] if gws else None,
            "injury": ist, "injury_risk": ist["risk_label"] if ist else None,
            "injury_rr": ist["risk_rr"] if ist else None, "acwr": ist["acwr"] if ist else None,
            "return_speed": ist["speed"] if ist and ist["n_returns"] else None,
            "allcomp_mins": sum(b["mins"] for b in wl["by_comp"].values()) if wl else None,
            "mins_14d": wl["mins_14d"] if wl else None,
            "load_label": wl["label"] if wl else None,
            "load_min_mult": wl["min_mult"] if wl else None, "load_perf_mult": wl["perf_mult"] if wl else None,
            "congested_gws": sum(1 for fl in fixtures_by_gw for f in fl if f["congested"]),
        })

    current = next((e["id"] for e in boot["events"] if e["is_current"]), None)
    try:
        splits = team_splits(boot, season)
    except Exception:
        splits = []
    nxt = next((e for e in boot["events"] if e["is_next"]), None)
    return {
        "next_deadline": nxt["deadline_time_epoch"] if nxt else None,
        "calibration": calib,
        "team_splits": splits,
        "players": players, "gws": gws, "current_gw": current,
        "weights": [round(decay ** i, 4) for i in range(len(gws))],
        "ratings": ratings, "teams": {t["id"]: {"name": t["name"], "short": t["short_name"]} for t in boot["teams"]},
        "fixtures": fx, "cups": cup_sched, "season": season, "understat_matched": len(us_match),
        "chips": [{"name": c["name"], "start": c["start_event"], "stop": c["stop_event"]} for c in boot["chips"]],
        "sources": {
            "fotmob": {"ok": fm["ok"], "matched": len(fm["players"]), "with_logs": len(raws), "error": fm["error"]},
            "cups": {"by_comp": cup_sources, "missing": [c for c, s in cup_sources.items() if not s],
                     "fixtures": sum(len(v) for v in cup_sched.values())},
            "load_priors": priors,
            "injury_model": {k: inj[k] for k in ("risk_model", "curves", "rating_curves", "curve_samples")} if inj else None,
        },
    }
