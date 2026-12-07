"""UCL squad analysis. UEFA only reveals a user's team after logging in to UEFA, so the squad is entered once
in the app (squad builder) and saved to the user's account."""
from datetime import datetime, timezone
from itertools import combinations

from fpl.optimizer import CHIP_POOL, optimise
from fpl.team import best_order, _pair, _transfer_advice, _verdict, scenario_count


def analyse(model, squad_cfg, hit_cost=4, locked=(), banned=(), with_scenarios=True, opt_players=None, max_k=None):
    players = model["players"]
    by_id = {p["id"]: p for p in players}
    rules = model["rules"]
    weights = model["weights"]
    squad_ids = [i for i in (squad_cfg.get("squad") or []) if i in by_id]
    if len(squad_ids) != 15:
        return {"needs_squad": True, "squad_ids": squad_ids,
                "message": "Pick your 15 UCL Fantasy players (2 GK, 5 DEF, 5 MID, 3 FWD) to get recommendations."}
    bank = int(round(float(squad_cfg.get("bank", 0)) * 10))
    ft = int(squad_cfg.get("ft", rules["ft_per_gw"]))
    sell = {i: by_id[i]["now_cost"] for i in squad_ids}  # UCL Fantasy sells at the current price
    team_counts = {}
    for i in squad_ids:
        team_counts[by_id[i]["team"]] = team_counts.get(by_id[i]["team"], 0) + 1

    days = match_days(model)
    subs = rules.get("subs_between_days", 0)
    plan = plan_lineup(squad_ids, by_id, days, subs)
    squad = []
    for slot, i in enumerate(plan["xi"] + plan["bench"], start=1):
        p = by_id[i]
        budget = sell[i] + bank
        alts = [q for q in players if q["pos"] == p["pos"] and q["id"] not in squad_ids and q["now_cost"] <= budget
                and q["status"] != "u" and (team_counts.get(q["team"], 0) < rules["team_limit"] or q["team"] == p["team"])]
        best = max(alts, key=lambda q: sum(x * w for x, w in zip(q["xp"], weights)), default=None)
        squad.append({**p, "slot": slot, "multiplier": 1, "is_captain": False, "is_vice": False,
                      "sell_price": sell[i] / 10, **_verdict(p, best, bank, sell, weights)})
    for s_ in squad:
        s_["is_captain"], s_["is_vice"] = s_["id"] == plan["captain"], s_["id"] == plan["vice"]
        s_["match_day"] = plan["days"][s_["id"]]
    keeper = keeper_bonus(model)

    scenarios = []
    if with_scenarios:
        for k in range(0, scenario_count(ft, max_k) + 1):
            r = optimise(opt_players or players, squad_ids, sell, bank, ft, weights, max_transfers=k, hit_cost=hit_cost,
                         locked=locked, banned=banned, team_limit=rules["team_limit"], exact_transfers=True,
                         split={"ids": {p["id"]: _day(p, days) for p in players if p["pos"] == "GKP"}, "bonus": keeper}
                         if len(set(days.values())) > 1 else None)
            if r:
                r["max_transfers"] = k
                scenarios.append(r)
    base = scenarios[0]["objective"] if scenarios else 0
    for s in scenarios:
        s["gain"] = round(s["objective"] - base, 2)
        s["pairs"] = _pair(s["out"], s["in"], by_id)
    best = max(scenarios, key=lambda s: s["objective"]) if scenarios else None
    for sc in scenarios:  # each plan's line-up for the coming matchday, planned around the two days
        lp = plan_lineup(sc["squad"], by_id, days, subs)
        sc.update(xi_next=lp["xi"], bench_next=lp["bench"], lineup=lp)
        sc["captains"] = [lp["captain"]] + sc["captains"][1:]
    return {
        "entry": {"id": None, "name": squad_cfg.get("name") or "My UCL team", "manager": "", "overall_rank": None,
                  "points": sum(by_id[i]["total_points"] for i in squad_ids), "gw_points": None, "leagues": [], "chips_used": []},
        "picks_gw": model["current_gw"], "bank": bank / 10, "free_transfers": ft,
        "squad_value": round((sum(sell.values()) + bank) / 10, 1),
        "squad": squad, "scenarios": scenarios, "best": best,
        "advice": _transfer_advice(scenarios, best, ft) if scenarios else "",
        "comp": "ucl", "lineup": plan, "keeper_bonus": keeper,
        "day_dates": {str(v): k.isoformat() for k, v in days.items()},
    }


# ------------------------------------------------------------------ line-up across a two-day matchday
FORMATION = {"GKP": (1, 1), "DEF": (3, 5), "MID": (2, 5), "FWD": (1, 3)}
BLANK_PTS = 1.5  # roughly what a starter who blanks still scores (appearance points)


def match_days(model):
    """{date: day number} for the coming matchday (day 1 = its first date), from every fixture's kickoff."""
    dates = sorted({datetime.fromtimestamp(p["next_kickoff"], timezone.utc).date() for p in model["players"] if p.get("next_kickoff")})
    return {d: k + 1 for k, d in enumerate(dates)}


def _day(p, days):
    return days.get(datetime.fromtimestamp(p["next_kickoff"], timezone.utc).date()) if p.get("next_kickoff") else None


def _legal(counts):
    return all(lo <= counts.get(pos, 0) <= hi for pos, (lo, hi) in FORMATION.items())


def plan_lineup(ids, by_id, days, subs):
    """Best XI, bench order and captain for a matchday played over two days, when up to `subs` substitutions can be made
    between the days (a bench player whose match hasn't started replaces a starter whose match has).

    Value of a line-up = xP of the XI + captain + the expected gain from those substitutions: a day-1 starter who blanks
    (chance p_blank) can be swapped for a day-2 bench player (worth his xP instead of ~BLANK_PTS). The armband can move
    the same way. All line-ups are tried."""
    ps = [by_id[i] for i in ids]
    by_pos = {pos: [p for p in ps if p["pos"] == pos] for pos in FORMATION}
    day = {p["id"]: _day(p, days) for p in ps}
    two_days = len(set(days.values())) > 1
    best = None
    for gk in by_pos["GKP"]:
        for d in range(FORMATION["DEF"][0], FORMATION["DEF"][1] + 1):
            for f in range(FORMATION["FWD"][0], FORMATION["FWD"][1] + 1):
                m = 10 - d - f
                if not FORMATION["MID"][0] <= m <= FORMATION["MID"][1]:
                    continue
                for de in combinations(by_pos["DEF"], d):
                    for mi in combinations(by_pos["MID"], m):
                        for fw in combinations(by_pos["FWD"], f):
                            xi = [gk, *de, *mi, *fw]
                            v = _value(xi, [p for p in ps if p not in xi], day, subs if two_days else 0)
                            if best is None or v[0] > best[0]:
                                best = (v[0], xi, v[1], v[2])
    _, xi, swaps, cap = best
    bench = [p for p in ps if p not in xi]
    # keeper first (as UEFA lists it), then day-2 players before day-1 ones, best first
    bench.sort(key=lambda p: (p["pos"] != "GKP", day[p["id"]] == 1, -p["xp_next"]))
    gks = by_pos["GKP"]
    return {"xi": [p["id"] for p in xi], "bench": [p["id"] for p in bench], "captain": cap["captain"], "vice": cap["switch_to"],
            "swaps": swaps, "captain_switch": cap, "days": {p["id"]: day[p["id"]] for p in ps}, "two_days": two_days,
            "subs_allowed": subs, "keepers_split": len({day[g["id"]] for g in gks}) > 1}


def _value(xi, bench, day, subs):
    total = sum(p["xp_next"] for p in xi)
    counts = {pos: sum(1 for p in xi if p["pos"] == pos) for pos in FORMATION}
    # substitutions: best pairs (day-1 starter out, day-2 bench player in), keeping a legal formation
    pairs = []
    for s in xi:
        if day[s["id"]] != 1:
            continue
        for b in bench:
            if day[b["id"]] != 2 or b["status"] == "u" or (s["pos"] == "GKP") != (b["pos"] == "GKP"):
                continue
            gain = s["p_blank"] * max(0.0, b["xp_next"] - BLANK_PTS)
            if gain > 0:
                pairs.append((gain, s, b))
    pairs.sort(key=lambda x: -x[0])
    used, swaps, c = set(), [], dict(counts)
    for gain, s, b in pairs:
        if len(swaps) >= subs or s["id"] in used or b["id"] in used:
            continue
        c2 = dict(c); c2[s["pos"]] -= 1; c2[b["pos"]] += 1
        if not _legal(c2):
            continue
        c, used = c2, used | {s["id"], b["id"]}
        swaps.append({"out": s["id"], "in": b["id"], "gain": round(gain, 2), "p_blank": s["p_blank"]})
    total += sum(x["gain"] for x in swaps)
    # captain: a day-1 captain who blanks can hand the armband to a day-2 starter
    best_cap = None
    day2 = sorted((p for p in xi if day[p["id"]] == 2), key=lambda p: -p["xp_next"])
    for cpt in xi:
        alt = day2[0] if day[cpt["id"]] == 1 and day2 and subs else None
        v = cpt["xp_next"] + (cpt["p_blank"] * max(0.0, alt["xp_next"] - BLANK_PTS) if alt else 0.0)
        if best_cap is None or v > best_cap[0]:
            best_cap = (v, {"captain": cpt["id"], "switch_to": (alt or max((p for p in xi if p is not cpt), key=lambda p: p["xp_next"]))["id"],
                            "switchable": alt is not None, "gain": round(v - cpt["xp_next"], 2)})
    return total + best_cap[0], swaps, best_cap[1]


def keeper_bonus(model):
    """What owning keepers on different days is worth: the usual chance a starting keeper blanks times what a decent
    backup keeper then adds. Used as a bonus in the transfer optimiser."""
    gks = sorted((p for p in model["players"] if p["pos"] == "GKP" and p["status"] == "a"), key=lambda p: -p["xp_next"])[:12]
    if len(gks) < 4:
        return 0.0
    mid = lambda xs: sorted(xs)[len(xs) // 2]
    return round(mid([g["p_blank"] for g in gks]) * max(0.0, mid([g["xp_next"] for g in gks]) - BLANK_PTS), 2)


def chips(model, squad_cfg):
    """Wildcard (rebuild for the next 4 matchdays) and Limitless (one matchday, no budget limit) by matchday."""
    players = model["players"]
    by_id = {p["id"]: p for p in players}
    rules = model["rules"]
    ids = [i for i in (squad_cfg.get("squad") or []) if i in by_id]
    if len(ids) != 15:
        return {"needs_squad": True}
    bank = int(round(float(squad_cfg.get("bank", 0)) * 10))
    sell = {i: by_id[i]["now_cost"] for i in ids}
    T = len(model["gws"])
    weeks = []
    for t, md in enumerate(model["gws"]):
        w1 = [1.0 if k == t else 0.0 for k in range(T)]
        cur = optimise(players, ids, sell, bank, 0, w1, max_transfers=0, bench_weight=0.0, pool_sizes=CHIP_POOL,
                       team_limit=rules["team_limit"])
        lim = optimise(players, ids, sell, 100000, 15, w1, max_transfers=15, hit_cost=0, bench_weight=0.0,
                       pool_sizes=CHIP_POOL, team_limit=rules["team_limit"])
        w4 = [0.9 ** (k - t) if t <= k < t + 4 else 0.0 for k in range(T)]
        wc = optimise(players, ids, sell, bank, 15, w4, max_transfers=15, hit_cost=0, pool_sizes=CHIP_POOL,
                      team_limit=rules["team_limit"])
        nrm = optimise(players, ids, sell, bank, rules["ft_per_gw"], w4, hit_cost=4, pool_sizes=CHIP_POOL,
                       team_limit=rules["team_limit"])
        weeks.append({"gw": md, "dgw_teams": 0, "bgw_teams": 0,
                      "lim": {"value": round((lim["objective"] if lim else 0) - (cur["objective"] if cur else 0), 2),
                              "xi": lim["xi_next"] if lim else [], "bench": lim["bench_next"] if lim else [],
                              "captain": lim["captains"][0] if lim else None,
                              "xp": {i: by_id[i]["xp"][t] for i in (lim["squad"] if lim else [])}},
                      "wc": {"value": round((wc["objective"] if wc else 0) - (nrm["objective"] if nrm else 0), 2),
                             "in": wc["in"] if wc else [], "out": wc["out"] if wc else [], "span": min(4, T - t)}})
    rec = []
    for key, name in (("wc", "Wildcard"), ("lim", "Limitless")):
        order = sorted(weeks, key=lambda w: -w[key]["value"])
        b = order[0] if order else None
        rec.append({"chip": key.upper(), "name": name, "available": True, "best_gw": b["gw"] if b else None,
                    "gain": b[key]["value"] if b else None, "edge": None, "rivals_holding": None,
                    "alternatives": [{"gw": w["gw"], "gain": w[key]["value"], "edge": None} for w in order[1:4]],
                    "advice": (f"{name} in MD{b['gw']} projects +{b[key]['value']:.1f} pts"
                               + (" over the next 4 matchdays vs normal transfers." if key == "wc" else " for that matchday vs your squad (no budget limit).")
                               + " Neither chip can be played on matchdays 1, 9 or 11.") if b else ""})
    return {"comp": "ucl", "weeks": weeks, "recommendations": rec, "chip_keys": [["wc", "Wildcard"], ["lim", "Limitless"]],
            "available": ["WC", "LIM"], "window_end": model["gws"][-1], "future_sets": [], "has_league": False,
            "next_gw": model["gws"][0]}
