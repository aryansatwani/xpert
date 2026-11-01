"""F1 Fantasy team optimiser, chip planner and plain-English explanations.

A team is 5 drivers + 2 constructors under the cost cap.  Each race one driver gets the DRS Boost (double points).
The optimiser plans transfers race by race over the horizon (2 free per race, 1 unused carries, max 3 banked,
-10 per extra transfer) and picks the DRS driver for every race.
"""
import math

import numpy as np
import pulp

from . import model as fm


def _solver():
    return pulp.HiGHS(msg=False, timeLimit=20) if "HiGHS" in pulp.listSolvers(onlyAvailable=True) \
        else pulp.PULP_CBC_CMD(msg=False, timeLimit=20)


def optimise(players, T, squad, bank, ft, budget=None, weights=None, locked=(), banned=(), max_first=None,
             free_first=False, hit=fm.TRANSFER_HIT, drs_mult=1.0):
    """Plan the best team for each of the next T races.  squad=[] plans from scratch (every pick free)."""
    P = [p for p in players if len(p["xp"]) >= T]
    by = {p["id"]: p for p in P}
    squad = [i for i in squad if i in by]
    weights = weights or [1.0] * T
    cap = budget if budget is not None else sum(by[i]["price"] for i in squad) + bank
    prob = pulp.LpProblem("f1", pulp.LpMaximize)
    x = {(p["id"], t): pulp.LpVariable(f"x_{p['id']}_{t}", cat="Binary") for p in P for t in range(T)}
    c = {(p["id"], t): pulp.LpVariable(f"c_{p['id']}_{t}", cat="Binary") for p in P if p["kind"] == "driver" for t in range(T)}
    tin = {(p["id"], t): pulp.LpVariable(f"i_{p['id']}_{t}", lowBound=0) for p in P for t in range(T)}
    free = [pulp.LpVariable(f"f_{t}", lowBound=0, upBound=fm.FT_MAX) for t in range(T + 1)]
    used = [pulp.LpVariable(f"u_{t}", lowBound=0) for t in range(T)]
    hits = [pulp.LpVariable(f"h_{t}", lowBound=0, cat="Integer") for t in range(T)]
    scratch = not squad
    obj = []
    for t in range(T):
        obj.append(weights[t] * pulp.lpSum(by[i]["xp"][t] * x[i, t] for i in by))
        obj.append(weights[t] * drs_mult * pulp.lpSum(by[i]["xp"][t] * c[i, t] for i in by if (i, t) in c))
        obj.append(-hit * hits[t])
        obj.append(-0.01 * pulp.lpSum(tin[i, t] for i in by))
        prob += pulp.lpSum(x[i, t] for i in by if by[i]["kind"] == "driver") == 5
        prob += pulp.lpSum(x[i, t] for i in by if by[i]["kind"] == "constructor") == 2
        prob += pulp.lpSum(by[i]["price"] * x[i, t] for i in by) <= cap + 1e-6
        prob += pulp.lpSum(c[i, t] for i in by if (i, t) in c) == 1
        for i in by:
            if (i, t) in c:
                prob += c[i, t] <= x[i, t]
            prev = (1 if i in squad else 0) if t == 0 else x[i, t - 1]
            prob += tin[i, t] >= x[i, t] - prev
            if i in locked:
                prob += x[i, t] == 1
            if i in banned:
                prob += x[i, t] == 0
        n = pulp.lpSum(tin[i, t] for i in by)
        if scratch or (free_first and t == 0):
            prob += hits[t] == 0
            prob += used[t] == 0
        else:
            prob += n <= used[t] + hits[t]
            prob += used[t] <= free[t]
        if t == 0 and max_first is not None:
            prob += n <= max_first
        prob += free[t + 1] <= free[t] - used[t] + fm.FT_PER_RACE
    prob += free[0] == min(ft, fm.FT_MAX)
    prob += pulp.lpSum(obj)
    prob.solve(_solver())
    if pulp.LpStatus[prob.status] not in ("Optimal", "Not Solved") or prob.objective is None:
        return None
    plan = []
    prev = set(squad)
    total = 0.0
    for t in range(T):
        team = [i for i in by if x[i, t].value() > 0.5]
        drs = next(i for i in by if (i, t) in c and c[i, t].value() > 0.5)
        # pair like with like (driver for driver, team for team), most expensive with most expensive
        key = lambda i: (by[i]["kind"], -by[i]["price"])
        outs, ins = sorted(prev - set(team), key=key), sorted(set(team) - prev, key=key)
        h = int(round(hits[t].value() or 0))
        xp = sum(by[i]["xp"][t] for i in team) + by[drs]["xp"][t] * drs_mult
        total += weights[t] * xp - hit * h
        plan.append({"t": t, "team": team, "drs": drs, "out": outs if squad or t else [], "in": ins if squad or t else [],
                     "hits": h, "xp": round(xp, 1), "cost": round(sum(by[i]["price"] for i in team), 1),
                     "free_before": round(free[t].value() or 0)})
        prev = set(team)
    return {"plan": plan, "total": round(total, 1), "cap": round(cap, 1)}


def _team_xp(by, team, t, drs_mult=1.0):
    if not team:
        return 0.0
    drv = [i for i in team if by[i]["kind"] == "driver"]
    best = max(drv, key=lambda i: by[i]["xp"][t]) if drv else None
    return sum(by[i]["xp"][t] for i in team) + (by[best]["xp"][t] * drs_mult if best else 0)


# ------------------------------------------------------------------ explanations
def _pct(x):
    return f"{round(100 * x)}%"


def _place(x):
    x = int(round(x))
    return f"P{max(1, x)}"


def player_story(p, race, t, simple=True, model_types=None):
    """Why a driver/constructor projects the way it does at this race, in plain English (or compact numbers)."""
    pr = p["proj"][t]
    if p["kind"] == "constructor":
        if simple:
            bits = [f"{p['name']} score from both of their drivers, plus pit stops and a qualifying bonus."]
            if pr.get("p_both_q3", 0) > 0.5:
                bits.append(f"Both cars usually make the top-10 in qualifying ({_pct(pr['p_both_q3'])} chance here), worth the biggest bonus.")
            if pr.get("p_dnf_any", 0) > 0.3:
                bits.append(f"Risk: there's a {_pct(pr['p_dnf_any'])} chance at least one of their cars doesn't finish (-20 each).")
            return " ".join(bits)
        return (f"{p['code']}: {pr['xp']:.1f} xP (P10–P90 {pr['p10']:.0f}…{pr['p90']:.0f}); both-Q3 {_pct(pr.get('p_both_q3', 0))}, "
                f"any-DNF {_pct(pr.get('p_dnf_any', 0))}, pit-stop/extras {pr.get('extra', 0):+.1f}/race")
    if not simple:
        return (f"{p['code']}: {pr['xp']:.1f} xP (Q {pr['xp_quali']:.1f} · S {pr['xp_sprint']:.1f} · R {pr['xp_race']:.1f}); "
                f"grid ~{pr['exp_grid']:.1f}, win {_pct(pr['p_win'])}, podium {_pct(pr['p_podium'])}, top-10 {_pct(pr['p_points'])}, "
                f"DNF {_pct(pr['p_dnf'])}; adj {pr['adj']:+.2f} pos (driver@circuit {pr['d_adj']:+.2f} n={pr['d_n']}, "
                f"team@circuit {pr['c_adj']:+.2f}, track-type {pr['t_adj']:+.2f}); race-craft {-p.get('delta', 0):+.2f}")
    bits = [f"Expected to start around {_place(pr['exp_grid'])}"]
    if pr["p_win"] >= 0.15:
        bits[-1] += f" and wins about {_pct(pr['p_win'])} of our simulated races"
    elif pr["p_podium"] >= 0.25:
        bits[-1] += f" with a {_pct(pr['p_podium'])} chance of a podium (top 3)"
    elif pr["p_points"] >= 0.4:
        bits[-1] += f" and finishes in the points (top 10) {_pct(pr['p_points'])} of the time"
    bits[-1] += "."
    d = p.get("delta", 0)
    if d <= -1.0:
        bits.append("Strong on Sundays: usually finishes higher than where they start.")
    elif d >= 1.0:
        bits.append("Tends to lose places in races compared with their qualifying pace.")
    if pr["d_adj"] >= 0.8 and pr["d_n"] >= 2:
        bits.append(f"Has a good record at this track ({pr['d_n']} past races here).")
    elif pr["d_adj"] <= -0.8 and pr["d_n"] >= 2:
        bits.append("Has struggled at this track before.")
    typ = race.get("type")
    if pr["t_adj"] >= 0.5:
        bits.append(f"The car has been extra quick on this kind of track this year ({(model_types or {}).get(typ, typ)}).")
    elif pr["t_adj"] <= -0.5:
        bits.append(f"The car has been weaker on this kind of track this year ({(model_types or {}).get(typ, typ)}).")
    if race.get("sprint"):
        bits.append(f"Sprint weekend: an extra short race adds about {pr['xp_sprint']:.0f} points on average.")
    if pr["p_dnf"] >= 0.2:
        bits.append(f"Watch out: {_pct(pr['p_dnf'])} chance of not finishing (-20).")
    return " ".join(bits)


def transfer_text(by, race_names, step, T, simple, types):
    """One race's transfers explained."""
    out = []
    pairs = list(zip(step["out"], step["in"]))
    for o, i in pairs:
        po, pi = by[o], by[i]
        gain = sum(pi["xp"][t] - po["xp"][t] for t in range(step["t"], T))
        cost = pi["price"] - po["price"]
        if simple:
            n = T - step["t"]
            span = f"the next {n} races" if n > 1 else "this race"
            if gain >= 0:
                s = f"Swap {po['name']} out for {pi['name']}: about {gain:.0f} more points over {span}"
                s += f", costing ${cost:.1f}m more." if cost >= 0.05 else (f", and saves ${-cost:.1f}m." if cost <= -0.05 else ".")
            else:
                s = (f"Swap {po['name']} out for {pi['name']}: this one scores about {-gain:.0f} fewer points over {span}, "
                     f"but frees up ${-cost:.1f}m so you can afford the bigger upgrades above.")
            out.append({"out": o, "in": i, "gain": round(gain, 1), "cost": round(cost, 1), "text": s})
        else:
            out.append({"out": o, "in": i, "gain": round(gain, 1), "cost": round(cost, 1),
                        "text": f"{po['code']} → {pi['code']}: {gain:+.1f} xP over {T - step['t']} (Δ${cost:+.1f}m)"})
    return sorted(out, key=lambda e: -e["gain"])


GLOSSARY = [
    ("Qualifying", "Saturday's timed session. The fastest driver starts first (pole). Top 10 score points."),
    ("Grid", "The starting order for the race, set by qualifying."),
    ("Sprint", "A short Saturday race on some weekends (about a third of the distance). Top 8 score points."),
    ("DRS Boost", "Your captain. The driver you pick scores double points that weekend."),
    ("Constructor", "The team (e.g. Ferrari). Scores from both of its drivers, plus pit-stop and qualifying bonuses."),
    ("DNF", "Did Not Finish: crashes or breakdowns cost -20 points."),
    ("Positions gained", "+1 for every place a driver gains between the start and the finish (and -1 per place lost)."),
    ("Overtakes", "+1 for every on-track overtake."),
    ("Free transfers", "You get 2 swaps every race; 1 unused swap carries over. Each extra swap costs -10."),
    ("Cost cap", "Your 5 drivers + 2 constructors must fit in your budget (starts at $100m and grows as your picks rise in price)."),
]


# ------------------------------------------------------------------ main entry
def analyse(m, cfg, horizon=3, ft=None, chips_used=(), locked=(), banned=(), simple=True):
    players = m["players"]
    by = {p["id"]: p for p in players}
    races = [r for r in m["races"] if r["gameday"] in m["upcoming"]]
    T = max(1, min(horizon, len(races)))
    races = races[:T]
    squad = [int(i) for i in (cfg.get("squad") or []) if int(i) in by]
    types = m.get("type_text", {})
    if len(squad) != 7:
        return {"needs_squad": True, "races": races, "rules": m["rules"], "glossary": GLOSSARY,
                "scratch": _scratch(m, races, T, simple, types)}
    bank = float(cfg.get("bank") if cfg.get("bank") not in (None, "") else max(0.0, m["rules"]["budget"] - sum(by[i]["price"] for i in squad)))
    ft = int(ft if ft not in (None, "") else cfg.get("ft") or fm.FT_PER_RACE)
    weights = [0.9 ** t for t in range(T)]
    best = optimise(players, T, squad, bank, ft, weights=weights, locked=set(locked), banned=set(banned))
    hold = optimise(players, T, squad, bank, ft, weights=weights, max_first=0, locked=set(locked), banned=set(banned))
    one = optimise(players, T, squad, bank, ft, weights=weights, max_first=1, locked=set(locked), banned=set(banned))
    scenarios = []
    for key, label, r in (("best", "Best plan", best), ("one", "One swap now", one), ("hold", "No swaps this race", hold)):
        if r:
            scenarios.append({"key": key, "label": label, "total": r["total"],
                              "steps": [{**s, "explain": transfer_text(by, None, s, T, simple, types)} for s in r["plan"]]})
    cur_drs = max((i for i in squad if by[i]["kind"] == "driver"), key=lambda i: by[i]["xp"][0])
    squad_rows = []
    for i in squad:
        p = by[i]
        squad_rows.append({"id": i, "xp": [round(x, 1) for x in p["xp"][:T]], "story": player_story(p, races[0], 0, simple, types),
                           "verdict": None})
    step0 = best["plan"][0] if best else None
    for row in squad_rows:
        row["verdict"] = "sell" if step0 and row["id"] in step0["out"] else "keep"
    advice = _advice(by, races, best, hold, squad, cur_drs, simple, types, T)
    return {
        "races": races, "T": T, "squad": squad_rows, "bank": round(bank, 1), "ft": ft,
        "value": round(sum(by[i]["price"] for i in squad), 1), "drs": cur_drs,
        "team_xp_next": round(_team_xp(by, squad, 0), 1), "scenarios": scenarios, "advice": advice,
        "chips": chip_plan(m, squad, bank, races, set(chips_used), simple, best),
        "rules": m["rules"], "glossary": GLOSSARY,
    }


def _advice(by, races, best, hold, squad, drs, simple, types, T):
    r0 = races[0]
    lines = []
    if not best:
        return ["Couldn't find a valid plan (check your budget)."]
    s0 = best["plan"][0]
    gain = best["total"] - (hold["total"] if hold else best["total"])
    drs_pick = by[s0["drs"]]
    if simple:
        lines.append(f"Next up: the {r0['name']} in {r0.get('locality') or r0.get('country')}. "
                     + (f"It's a sprint weekend, so there are two races to score in. " if r0.get("sprint") else "")
                     + f"It's a {types.get(r0['type'], r0['type'])}.")
        if s0["out"]:
            names = ", ".join(f"{by[o]['name']} → {by[i]['name']}" for o, i in zip(s0["out"], s0["in"]))
            lines.append(f"Make {len(s0['out'])} swap{'s' if len(s0['out']) > 1 else ''}: {names}."
                         + (f" This costs {s0['hits'] * 10} points in penalties but is still worth it." if s0["hits"] else " This uses only your free transfers.")
                         + f" Over the next {T} races it should earn you about {gain:.0f} more points than doing nothing.")
        else:
            lines.append("Keep your team as it is this week: no swap gains enough points to be worth it. "
                         "Your unused free transfer carries over to the next race.")
        lines.append(f"Give the DRS Boost (double points) to {drs_pick['name']}: we expect about "
                     f"{by[s0['drs']]['xp'][0]:.0f} points from this driver, the most in your team.")
        lines.append(player_story(drs_pick, r0, 0, True, types))
    else:
        lines.append(f"{r0['name']} ({'sprint' if r0.get('sprint') else 'standard'} weekend, {r0['type']}). Plan gain vs hold: {gain:+.1f} weighted xP.")
        if s0["out"]:
            lines.append("Transfers: " + ", ".join(f"{by[o]['code']}→{by[i]['code']}" for o, i in zip(s0["out"], s0["in"]))
                         + (f" (-{s0['hits'] * 10} hit)" if s0["hits"] else ""))
        else:
            lines.append("Roll transfers.")
        lines.append(f"DRS: {drs_pick['code']} ({by[s0['drs']]['xp'][0]:.1f} xP)")
    return lines


def _scratch(m, races, T, simple, types):
    """Best team from scratch on the full budget (used before a squad is saved, and for the Wildcard)."""
    r = optimise(m["players"], T, [], 0.0, 0, budget=m["rules"]["budget"], weights=[0.9 ** t for t in range(T)])
    if not r:
        return None
    by = {p["id"]: p for p in m["players"]}
    team = r["plan"][0]["team"]
    return {"team": team, "drs": r["plan"][0]["drs"], "cost": r["plan"][0]["cost"], "xp_next": r["plan"][0]["xp"],
            "stories": {i: player_story(by[i], races[0], 0, simple, types) for i in team}}


def chip_plan(m, squad, bank, races, used, simple, best):
    """When each chip is worth most over the remaining races (not just the planning horizon)."""
    players = m["players"]
    by = {p["id"]: p for p in players}
    all_races = [r for r in m["races"] if r["gameday"] in m["upcoming"]]
    R = len(all_races)
    plan_team = {t: (best["plan"][t]["team"] if best and t < len(best["plan"]) else squad) for t in range(R)}
    out = []
    rng = np.random.default_rng(3)

    def ok(p):
        return len(p["xp"]) >= R

    pool = [p for p in players if ok(p)]
    # limitless: unlimited budget for one race, team returns afterwards
    if "limitless" not in used:
        vals = []
        for t in range(R):
            drv = sorted([p for p in pool if p["kind"] == "driver"], key=lambda p: -p["xp"][t])[:5]
            ctr = sorted([p for p in pool if p["kind"] == "constructor"], key=lambda p: -p["xp"][t])[:2]
            dream = sum(p["xp"][t] for p in drv + ctr) + drv[0]["xp"][t]
            vals.append(dream - _team_xp(by, plan_team.get(t, squad), t))
        out.append(_chip("limitless", all_races, vals, simple,
                         "Pick any team you like for one race, with no budget limit; it switches back afterwards.",
                         "Best when the gap between a dream team and yours is biggest (often sprint weekends with extra points)."))
    if "extra_drs" not in used:
        vals = [max(by[i]["xp"][t] for i in plan_team.get(t, squad) if by[i]["kind"] == "driver") for t in range(R)]
        out.append(_chip("extra_drs", all_races, vals, simple,
                         "One driver scores triple points instead of double.",
                         "Use it on the weekend your best driver is expected to score the most (sprint weekends, strong tracks)."))
    if "no_negative" not in used:
        vals = []
        for t in range(R):
            vals.append(-sum(by[i]["proj"][t].get("neg", 0) for i in plan_team.get(t, squad)))
        out.append(_chip("no_negative", all_races, vals, simple,
                         "Any negative scores (crashes, lost places) count as zero for one race.",
                         "Best at chaotic tracks with lots of crashes (street circuits, wet weather)."))
    if "autopilot" not in used:
        vals = []
        for t in range(R):
            drv = [i for i in plan_team.get(t, squad) if by[i]["kind"] == "driver"]
            mu = np.array([by[i]["xp"][t] for i in drv])
            sd = np.array([max(3.0, (by[i]["proj"][t]["p90"] - by[i]["proj"][t]["p10"]) / 2.56) for i in drv])
            draws = mu + sd * rng.standard_normal((4000, len(drv)))
            vals.append(float(draws.max(axis=1).mean() - mu.max()))
        out.append(_chip("autopilot", all_races, vals, simple,
                         "The DRS Boost automatically goes to your highest-scoring driver after the race.",
                         "Best when your drivers are close to each other and it's hard to know who'll score most."))
    if "wildcard" not in used:
        T = min(4, R)
        cur = optimise(players, T, squad, bank, 2, weights=[1.0] * T)
        wc = optimise(players, T, squad, bank, 2, weights=[1.0] * T, free_first=True)
        gain = (wc["total"] - cur["total"]) if (wc and cur) else 0.0
        out.append({"chip": "wildcard", "name": fm.CHIP_NAMES["wildcard"], "best_gameday": all_races[0]["gameday"] if gain > 15 else None,
                    "best_race": all_races[0]["name"] if gain > 15 else None, "value": round(gain, 1),
                    "verdict": "use now" if gain > 15 else "save",
                    "text": (f"Rebuild your whole team for free. Right now that would gain about {gain:.0f} points over the next {T} races"
                             + (" — worth using now." if gain > 15 else " — not enough to be worth it yet; keep it for later.")) if simple else
                            f"WC gain over {T} races: {gain:+.1f} xP (threshold 15)", "by_race": []})
    if "final_fix" not in used:
        out.append({"chip": "final_fix", "name": fm.CHIP_NAMES["final_fix"], "best_gameday": None, "best_race": None, "value": None,
                    "verdict": "keep for emergencies", "by_race": [],
                    "text": "Lets you swap one driver after qualifying. Keep it for when one of your drivers crashes in qualifying or gets a grid penalty."
                    if simple else "Reactive: hold for a post-quali disaster (Q1 crash / grid penalty)."})
    return out


def _chip(key, races, vals, simple, what, when):
    i = int(np.argmax(vals)) if vals else 0
    r = races[i] if races else {}
    by_race = [{"gameday": races[t]["gameday"], "value": round(v, 1)} for t, v in enumerate(vals)]
    if simple:
        text = f"{what} Best race: {r.get('name')} (about {vals[i]:.0f} extra points). {when}"
    else:
        text = f"Peak {vals[i]:+.1f} xP at GD{r.get('gameday')} {r.get('name')}; median {float(np.median(vals)):+.1f}"
    return {"chip": key, "name": fm.CHIP_NAMES[key], "best_gameday": r.get("gameday"), "best_race": r.get("name"),
            "value": round(vals[i], 1), "verdict": "now" if i == 0 else "later", "text": text, "by_race": by_race}


def best_teams(m, simple=True):
    """For every upcoming race: best team on the budget, and the no-limit (Limitless) team."""
    races = [r for r in m["races"] if r["gameday"] in m["upcoming"]]
    by = {p["id"]: p for p in m["players"]}
    out = []
    for t, race in enumerate(races):
        w = [1.0 if k == t else 0.0 for k in range(t + 1)]
        r = optimise(m["players"], t + 1, [], 0.0, 0, budget=m["rules"]["budget"], weights=w)
        nolimit = optimise(m["players"], t + 1, [], 0.0, 0, budget=1000.0, weights=w)
        row = {"gameday": race["gameday"], "name": race["name"]}
        for key, res in (("budget", r), ("limitless", nolimit)):
            if res:
                s = res["plan"][t]
                row[key] = {"team": s["team"], "drs": s["drs"], "xp": s["xp"], "cost": s["cost"]}
        out.append(row)
    return out
