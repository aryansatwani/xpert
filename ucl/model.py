"""UCL Fantasy expected-points model.

Team strength (36 clubs from ~20 leagues on one scale):
  domestic goals for/against per game (FotMob league tables), relative to that league's average,
  compressed (^0.7, a big fish in a small pond is overstated) and scaled by a league-strength factor
  from the UEFA country ranking, then updated with this season's UCL results.
Players:
  share of their club's attack from FotMob xG/90 and xA/90 (any league), shrunk to a positional prior;
  minutes from FotMob all-competition match logs (incl. how often they start European games) and
  UEFA's availability flags; recoveries, saves, Player of the Match, outside-box goals and penalties won
  are modelled for UCL scoring (official 2026/27 rules).
"""
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from fpl import data as fdata
from fpl import fotmob, injury, tracker, workload
from fpl.model import expected_floor_div, fdr, poisson_sf
from fpl.names import match_team, norm, player_score

from . import data

POS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
# official UCL Fantasy 2026/27 scoring
GOAL = {"GKP": 6, "DEF": 6, "MID": 5, "FWD": 4}
CS = {"GKP": 4, "DEF": 4, "MID": 1, "FWD": 0}
HOME, AWAY = 1.08, 0.92
# league strength, roughly following the UEFA country coefficient ranking (England = 1.0)
LEAGUE_FACTOR = {"ENG": 1.0, "ESP": 0.96, "ITA": 0.94, "GER": 0.93, "FRA": 0.86, "POR": 0.80, "NED": 0.78,
                 "BEL": 0.72, "TUR": 0.70, "CZE": 0.67, "AUT": 0.67, "SCO": 0.64, "GRE": 0.66, "SUI": 0.65,
                 "DEN": 0.64, "NOR": 0.63, "POL": 0.62, "CRO": 0.62, "UKR": 0.62, "SRB": 0.60, "ISR": 0.58,
                 "SWE": 0.58, "CYP": 0.57, "HUN": 0.56, "SVN": 0.52, "ROU": 0.55, "BUL": 0.52, "AZE": 0.52,
                 "KAZ": 0.50, "SVK": 0.52}
POT_PRIOR = {"Pot 1": (1.25, 0.80), "Pot 2": (1.05, 0.95), "Pot 3": (0.92, 1.08), "Pot 4": (0.80, 1.22)}
# positional priors per 90: share of team goals, share of team assists, recoveries, yellow cards, pens won
PRIOR = {"GKP": (0.0, 0.01, 3.0, 0.05, 0.0), "DEF": (0.05, 0.08, 5.5, 0.18, 0.006),
         "MID": (0.12, 0.17, 6.0, 0.17, 0.015), "FWD": (0.30, 0.15, 3.0, 0.12, 0.03)}
PRIOR_MINS = 450
MU_PRIOR = 1.5  # goals per team per UCL match


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _stats(pd):
    """FotMob season stats of the player's main competition: {id: (total, per90)} plus minutes."""
    out, mins = {}, 0.0
    fs = (pd or {}).get("firstSeasonStats") or {}
    for grp in ((fs.get("statsSection") or {}).get("items") or []):
        for it in grp.get("items", []):
            out[it.get("localizedTitleId")] = (_f(it.get("statValue")), _f(it.get("per90")))
    for it in ((fs.get("topStatCard") or {}).get("items") or []):
        if it.get("localizedTitleId") == "minutes_played":
            mins = _f(it.get("statValue"))
    return out, mins


def _domestic(team_json, fid):
    """(goals for/game, goals against/game, league avg goals/game, country code, games) from the club's league table."""
    for t in team_json.get("table") or []:
        d = t.get("data") or {}
        tables = [d.get("table")] + [x.get("table") for x in (d.get("tables") or [])]
        for tb in tables:
            rows = (tb or {}).get("all") or []
            me = next((r for r in rows if r.get("id") == fid), None)
            if not me:
                continue
            def gfga(r):
                try:
                    a, b = str(r["scoresStr"]).split("-")
                    return int(a), int(b)
                except Exception:
                    return 0, 0
            tot_g = sum(sum(gfga(r)) for r in rows) / 2
            tot_p = sum(r.get("played", 0) for r in rows) / 2
            gf, ga = gfga(me)
            n = me.get("played", 0)
            if n and tot_p:
                return gf / n, ga / n, tot_g / tot_p, d.get("ccode"), n
    return None


def build(horizon=6, decay=0.9):
    now = datetime.now(timezone.utc)
    cons = data.constraints()
    md_now = cons["matchdayId"]
    deadline = data.parse_time(cons.get("deadline"))
    fx_all = data.fixtures()
    teams_u = data.teams()
    plist = data.players(md_now)
    calib = tracker.calibration("ucl")

    mds = [m["mdId"] for m in fx_all if m["mdId"] >= md_now][:horizon]
    tname = {t["id"]: t for t in teams_u}

    # ---- FotMob: UCL clubs, their squads/logs and domestic tables
    lg = fdata._get(f"{fotmob.BASE}/leagues?id=42", "fotmob/league_ucl", 12 * fdata.HOUR)
    fm_rows = []
    for tb in lg.get("table") or []:
        d = tb.get("data") or {}
        for t in [d.get("table")] + [x.get("table") for x in (d.get("tables") or [])]:
            fm_rows += (t or {}).get("all") or []
    cands = {r["id"]: [r["name"], r.get("shortName", "")] for r in fm_rows}
    u2f = {}
    for t in teams_u:
        fid = match_team({"name": t["offName"], "short_name": t.get("countryCode") or t["shortName"]}, cands) or \
              match_team({"name": t["webName"], "short_name": t["shortName"]}, cands)
        if fid:
            u2f[t["id"]] = fid
    with ThreadPoolExecutor(6) as ex:
        fteams = dict(zip(u2f, ex.map(lambda tid: fotmob.team(u2f[tid]), u2f)))

    # ---- team ratings
    finished = [mt for m in fx_all for mt in m["match"] if str(mt.get("matchStatus")) == "2"]
    ucl_gf, ucl_ga, ucl_n = {}, {}, {}
    for mt in finished:
        hs, as_ = int(mt.get("htScore") or 0), int(mt.get("atScore") or 0)
        for tid, gf, ga in ((mt["htId"], hs, as_), (mt["atId"], as_, hs)):
            ucl_gf[tid] = ucl_gf.get(tid, 0) + gf; ucl_ga[tid] = ucl_ga.get(tid, 0) + ga; ucl_n[tid] = ucl_n.get(tid, 0) + 1
    games = sum(ucl_n.values())
    mu = (sum(ucl_gf.values()) + MU_PRIOR * 20) / (games + 20) if games else MU_PRIOR
    R, dom_gpg = {}, {}
    for t in teams_u:
        tid = t["id"]
        pa, pd_ = POT_PRIOR.get(t.get("htPtName"), (1.0, 1.0))
        dom = _domestic(fteams.get(tid) or {}, u2f.get(tid)) if tid in fteams else None
        if dom:
            gf, ga, avg, cc, n = dom
            lf = LEAGUE_FACTOR.get(cc, 0.6)
            w = min(n, 10) / 10
            att = (1 - w) * pa + w * lf * (gf / avg) ** 0.7
            dfn = (1 - w) * pd_ + w * (1 / lf) * (ga / avg) ** 0.7
            dom_gpg[tid] = gf
        else:
            att, dfn = pa, pd_
        R[tid] = {"att": att, "def": dfn, "dom": dom}
    ma = sum(r["att"] for r in R.values()) / len(R)
    md_ = sum(r["def"] for r in R.values()) / len(R)
    for tid, r in R.items():
        r["att"] /= ma; r["def"] /= md_
        n = ucl_n.get(tid, 0)
        if n:  # update with this season's UCL results (4 pseudo-games of prior)
            r["att"] = (4 * r["att"] + n * (ucl_gf[tid] / n) / mu) / (4 + n)
            r["def"] = (4 * r["def"] + n * (ucl_ga[tid] / n) / mu) / (4 + n)

    # ---- fixtures per team per matchday
    fx = {t["id"]: {m: [] for m in mds} for t in teams_u}
    for m in fx_all:
        if m["mdId"] not in mds:
            continue
        for mt in m["match"]:
            h, a = mt["htId"], mt["atId"]
            if h not in R or a not in R:
                continue
            lh = mu * R[h]["att"] * R[a]["def"] * HOME
            la = mu * R[a]["att"] * R[h]["def"] * AWAY
            ko = data.parse_time(mt.get("dateTime"))
            for tid, opp, home, gf, ga in ((h, a, True, lh, la), (a, h, False, la, lh)):
                am = gf / (mu * R[tid]["att"])
                dm = (mu * R[tid]["def"]) / ga if ga else 1.0
                fx[tid][m["mdId"]].append({"opp": opp, "home": home, "gf": gf, "ga": ga, "kickoff": ko,
                                           "att_mult": am, "def_mult": dm, "fdr_att": fdr(am), "fdr_def": fdr(dm)})

    # ---- map UEFA players to FotMob squad members, fetch their logs/stats
    want = {}
    for tid, tj in fteams.items():
        members = [m for g in ((tj or {}).get("squad") or {}).get("squad") or [] for m in (g.get("members") or [])
                   if (m.get("role") or {}).get("key") != "coach"]
        els = []
        for p in plist:
            if int(p["tId"]) != tid:
                continue
            first, _, last = (p.get("latinName") or p["pFName"]).partition(" ")
            web = p["pDName"].split(". ", 1)[-1]
            els.append(({"first_name": first, "second_name": last or first, "web_name": web}, p["id"]))
        pairs = sorted(((player_score(el, m["name"]), pid, m["id"], m) for el, pid in els for m in members),
                       key=lambda x: -x[0])
        ue, um = set(), set()
        for s, pid, mid, m in pairs:
            if s < 0.75 or pid in ue or mid in um:
                continue
            ue.add(pid); um.add(mid)
            want[pid] = (mid, m)
    with ThreadPoolExecutor(6) as ex:
        pdata = dict(zip(want, ex.map(lambda pid: fotmob.player(want[pid][0]), want)))
    raws = {}
    for pid, (mid, m) in want.items():
        try:
            raws[pid] = workload.raw_profile({"member": m, "data": pdata.get(pid)}, now)
        except Exception:
            pass
    priors = workload.population_priors(list(raws.values()))
    try:
        inj = injury.analyse(raws, {pid: pdata.get(pid) for pid in raws}, now)
    except Exception:
        inj = None
    season_start = now - timedelta(days=90)

    players = []
    weights = [round(decay ** i, 4) for i in range(len(mds))]
    for p in plist:
        pos = POS.get(p["skill"])
        tid = int(p["tId"])
        if not pos or tid not in R:
            continue
        pid = p["id"]
        stats, fm_mins = _stats(pdata.get(pid))
        pri = PRIOR[pos]
        team_g = max(dom_gpg.get(tid, mu * R[tid]["att"]), 0.6)
        # attacking shares from FotMob xG/xA (any league), shrunk to the positional prior
        xg_tot, xa_tot = stats.get("expected_goals", (0, 0))[0], stats.get("expected_assists", (0, 0))[0]
        k = PRIOR_MINS
        share_g = ((xg_tot / team_g) + pri[0] * k / 90) / ((fm_mins + k) / 90) if fm_mins else pri[0]
        share_a = ((xa_tot / (team_g * 0.7)) + pri[1] * k / 90) / ((fm_mins + k) / 90) if fm_mins else pri[1]
        rec90 = ((stats.get("recoveries", (0, 0))[0]) + pri[2] * k / 90) / ((fm_mins + k) / 90) if fm_mins else pri[2]
        uefa_mins = _f(p.get("minsPlyd"))
        yc90 = (_f(p.get("yC")) + pri[3] * k / 90) / ((uefa_mins + k) / 90)
        pen90 = (_f(p.get("pE")) + pri[4] * k / 90) / ((uefa_mins + k) / 90)
        saves90 = (_f(p.get("saves")) + 2.6 * k / 90) / ((uefa_mins + k) / 90) if pos == "GKP" else 0
        ob_frac = (_f(p.get("gOB")) + 0.12 * 4) / (_f(p.get("gS")) + 4)

        # minutes: recent club starts + how often they start European games, then UEFA availability
        raw = raws.get(pid)
        log = [m for m in (raw or {}).get("log", []) if m["_c"] != "INT"]
        if log:
            recent = log[-6:]
            w = [0.6 ** (len(recent) - 1 - i) for i in range(len(recent))]
            W = sum(w)
            p_start = sum(wi * m["_start"] for wi, m in zip(w, recent)) / W
            p_play = sum(wi * (m["_min"] > 0) for wi, m in zip(w, recent)) / W
            exp_m = sum(wi * m["_min"] for wi, m in zip(w, recent)) / W
            eur = [m for m in log if m["_c"] == "EUR"][-8:]
            if len(eur) >= 3:
                eur_sr = sum(m["_start"] for m in eur) / len(eur)
                p_start = 0.5 * p_start + 0.5 * eur_sr
                exp_m = 0.5 * exp_m + 0.5 * sum(m["_min"] for m in eur) / len(eur)
        else:
            frac = min(1.0, uefa_mins / max(1, 90 * max(1, md_now - 1)))
            p_start, p_play, exp_m = frac, min(1.0, frac + 0.15), 90 * frac * 0.95
        p60 = min(p_start * 0.92, exp_m / 90)
        status, chance, news = "a", None, p.get("trained") or ""
        if p.get("isActive") == 0 or p.get("pStatus") == "NIS":
            status, chance, news = "u", 0, "Not in the UCL squad / not available"
        elif p.get("pStatus") == "I":
            status, chance = "i", 0
            news = news or "Injured"
        elif p.get("pStatus") == "D":
            status, chance = "d", 50
            news = news or "Doubtful"
        if "Unlikely" in (p.get("trained") or ""):
            p_start, exp_m, p60 = p_start * 0.35, exp_m * 0.45, p60 * 0.35

        wl = None
        if raw:
            try:
                wl = {**workload.resilience(raw, priors), **workload.season_profile(raw, want[pid][1], season_start, now, None)}
            except Exception:
                wl = None
        ist = None
        if inj and raw:
            try:
                ist = injury.player_state(pid, raw, inj, now, {"status": status, "chance_of_playing_next_round": chance}, None)
            except Exception:
                ist = None
        hazard = ist["hazard_gw"] if ist else 0.0

        xp_by, fx_by = [], []
        for i, md in enumerate(mds):
            if status == "u":
                avail = 0.0
            elif status in ("i", "d"):
                c = (chance or 0) / 100
                avail = min(1.0, c + (1 - c) * i / 2)
            else:
                avail = 1.0
            avail *= (1 - hazard) ** i
            total, fl = 0.0, []
            for f in fx[tid][md]:
                m90 = exp_m * avail / 90
                pp, p6 = p_play * avail, p60 * avail
                lam = f["gf"]
                xg_m = share_g * lam * m90
                xa_m = share_a * lam * 0.7 * m90
                pts = pp * 1 + p6 * 1
                pts += GOAL[pos] * xg_m + 3 * xa_m + 1 * ob_frac * xg_m
                pts += CS[pos] * p6 * math.exp(-f["ga"])
                if pos in ("GKP", "DEF"):
                    pts -= expected_floor_div(f["ga"] * m90, 2)
                if pos == "GKP":
                    pts += expected_floor_div(saves90 * m90 * f["ga"] / mu, 3)
                pts += expected_floor_div(rec90 * m90, 3)
                p_potm = min(0.45, 0.015 + 0.28 * (xg_m + xa_m) + (0.04 * math.exp(-f["ga"]) if pos in ("GKP", "DEF") else 0)) * p6
                pts += 3 * p_potm
                pts += 2 * pen90 * m90 - 1 * yc90 * m90
                total += pts
                fl.append({"opp": tname[f["opp"]]["countryCode"] if tname.get(f["opp"]) else str(f["opp"]),
                           "opp_name": tname[f["opp"]]["webName"] if tname.get(f["opp"]) else "",
                           "home": f["home"], "att": round(f["att_mult"], 2), "cs": round(math.exp(-f["ga"]), 2),
                           "fdr_att": f["fdr_att"], "fdr_def": f["fdr_def"], "def_mult": round(f["def_mult"], 2),
                           "date": f["kickoff"].strftime("%a %d %b") if f.get("kickoff") else None,
                           "congested": False, "min_mult": None, "notes": [], "pre_rest": False, "ramp": None})
            xp_by.append(round(total * calib.get(pos, 1.0), 2))
            fx_by.append(fl)

        g, xg = _f(p.get("gS")), stats.get("expected_goals", (0, 0))[0]
        players.append({
            "id": int(pid), "name": p["pDName"], "full_name": p["pFName"], "team": tid,
            "team_short": tname[tid]["countryCode"] if tid in tname else p.get("cCode"), "team_name": p["tName"],
            "pos": pos, "pos_id": p["skill"], "price": _f(p["value"]), "now_cost": int(round(_f(p["value"]) * 10)),
            "own": _f(p.get("selPer")), "status": status, "news": news, "chance": chance,
            "total_points": int(_f(p.get("totPts"))), "form": _f(p.get("lastGdPoints")), "ppg": _f(p.get("avgPlayerPts")),
            "minutes": int(uefa_mins), "starts": None,
            "goals": int(g), "assists": int(_f(p.get("assist"))), "xg": round(xg, 2), "xa": round(stats.get("expected_assists", (0, 0))[0], 2),
            "xgi": round(xg + stats.get("expected_assists", (0, 0))[0], 2), "xgc": None,
            "g_minus_xg": round(stats.get("goals", (0, 0))[0] - xg, 2),
            "xg90": round(stats.get("expected_goals", (0, 0))[1], 3), "xa90": round(stats.get("expected_assists", (0, 0))[1], 3),
            "dc90": round(rec90, 2), "saves90": round(saves90, 2), "bonus90": None, "recoveries90": round(rec90, 2),
            "potm": int(_f(p.get("mOM"))), "balls_recovered": int(_f(p.get("bR"))),
            "cs": int(_f(p.get("cS"))), "bps": None, "ict": None, "pens": False, "set_pieces": False,
            "exp_mins": round(exp_m, 1), "p60": round(p60, 2), "p_start": round(p_start, 2),
            "last4_pts": round(_f(p.get("totPts")) / max(1, md_now - 1) * 4),  # per-matchday average, scaled to 4 "last4_xgi": round(xg + stats.get("expected_assists", (0, 0))[0], 2),
            "last4_mins": int(fm_mins),
            "shots90": round(stats.get("shots", (0, 0))[1], 2) if stats else None, "kp90": round(stats.get("chances_created", (0, 0))[1], 2) if stats else None,
            "xgchain90": None, "xgbuildup90": None, "npxg90": round(stats.get("non_penalty_xg", (0, 0))[1], 3) if stats else None,
            "xp": xp_by, "xp_next": xp_by[0] if xp_by else 0, "xp_total": round(sum(xp_by), 2),
            "xp_weighted": round(sum(x * w for x, w in zip(xp_by, weights)), 2), "fixtures": fx_by,
            "transfers_in_event": int(_f(p.get("mTransferIn"))), "transfers_out_event": int(_f(p.get("mTransferOut"))),
            "workload": wl, "flags": ([news] if news and status != "a" else []) + (["unlikely to start next game (UEFA)"] if "Unlikely" in (p.get("trained") or "") else []),
            "role_mult": 1.0, "injury": ist, "injury_risk": ist["risk_label"] if ist else None,
            "injury_rr": ist["risk_rr"] if ist else None, "acwr": ist["acwr"] if ist else None,
            "return_speed": ist["speed"] if ist and ist["n_returns"] else None,
            "home_away": workload.home_away(raw) if raw else None,
            "next_home": bool(fx[tid][mds[0]]) and fx[tid][mds[0]][0]["home"] if mds else None,
            "price_trend": None, "yellows": int(_f(p.get("yC"))),
            "allcomp_mins": sum(b["mins"] for b in wl["by_comp"].values()) if wl else None,
            "mins_14d": wl["mins_14d"] if wl else None, "load_label": wl["label"] if wl else None,
            "load_min_mult": wl["min_mult"] if wl else None, "load_perf_mult": wl["perf_mult"] if wl else None,
            "congested_gws": 0, "pot": p.get("ptName"),
        })

    return {
        "players": players, "gws": mds, "current_gw": md_now - 1 if md_now > 1 else None, "weights": weights,
        "teams": {t["id"]: {"name": t["webName"], "short": t["countryCode"]} for t in teams_u},
        "ratings": {"mu": mu, "teams": R, "source": "fotmob-domestic+ucl"},
        "fixtures": fx, "season": now.year if now.month >= 7 else now.year - 1,
        "understat_matched": 0, "next_deadline": deadline.timestamp() if deadline else None,
        "calibration": calib, "deadline_text": cons.get("deadline"),
        "rules": {"budget": float(cons.get("maxTeamValue", 100)), "team_limit": int(cons.get("maxTeamPlayers", 3)),
                  "ft_per_gw": 2, "ft_max": 2, "hit": 4, "chips": ["wildcard", "limitless"]},
        "sources": {"fotmob": {"ok": bool(fteams), "matched": len(want), "with_logs": len(raws), "error": None},
                    "espn": {"ok": False, "error": "not used for UCL", "fixtures": 0},
                    "load_priors": priors,
                    "injury_model": {k: inj[k] for k in ("risk_model", "curves", "rating_curves", "curve_samples")} if inj else None,
                    "uefa": {"players": len(plist), "teams": len(teams_u), "teams_mapped": len(u2f)}},
        "team_splits": [],
        "chips": [],
        "u2f": u2f,  # UEFA team id -> FotMob team id (manager profiles)
        "fm_positions": {int(pid): (m.get("positionIdsDesc") or "") for pid, (mid, m) in want.items()},
    }
