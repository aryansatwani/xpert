"""UCL squad analysis. UEFA only reveals a user's team after logging in to UEFA, so the squad is entered once
in the app (squad builder) and saved to the user's account."""
from fpl.optimizer import CHIP_POOL, optimise
from fpl.team import _pair, _transfer_advice, _verdict, scenario_count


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

    squad = []
    xi_guess = sorted(squad_ids, key=lambda i: -by_id[i]["xp_next"])
    for slot, i in enumerate(_best_order(squad_ids, by_id), start=1):
        p = by_id[i]
        budget = sell[i] + bank
        alts = [q for q in players if q["pos"] == p["pos"] and q["id"] not in squad_ids and q["now_cost"] <= budget
                and q["status"] != "u" and (team_counts.get(q["team"], 0) < rules["team_limit"] or q["team"] == p["team"])]
        best = max(alts, key=lambda q: sum(x * w for x, w in zip(q["xp"], weights)), default=None)
        squad.append({**p, "slot": slot, "multiplier": 1, "is_captain": False, "is_vice": False,
                      "sell_price": sell[i] / 10, **_verdict(p, best, bank, sell, weights)})
    xi = [s for s in squad if s["slot"] <= 11]
    cap = max(xi, key=lambda s: s["xp_next"])
    cap["is_captain"] = True

    scenarios = []
    if with_scenarios:
        for k in range(0, scenario_count(ft, max_k) + 1):
            r = optimise(opt_players or players, squad_ids, sell, bank, ft, weights, max_transfers=k, hit_cost=hit_cost,
                         locked=locked, banned=banned, team_limit=rules["team_limit"], exact_transfers=True)
            if r:
                r["max_transfers"] = k
                scenarios.append(r)
    base = scenarios[0]["objective"] if scenarios else 0
    for s in scenarios:
        s["gain"] = round(s["objective"] - base, 2)
        s["pairs"] = _pair(s["out"], s["in"], by_id)
    best = max(scenarios, key=lambda s: s["objective"]) if scenarios else None
    return {
        "entry": {"id": None, "name": squad_cfg.get("name") or "My UCL team", "manager": "", "overall_rank": None,
                  "points": sum(by_id[i]["total_points"] for i in squad_ids), "gw_points": None, "leagues": [], "chips_used": []},
        "picks_gw": model["current_gw"], "bank": bank / 10, "free_transfers": ft,
        "squad_value": round((sum(sell.values()) + bank) / 10, 1),
        "squad": squad, "scenarios": scenarios, "best": best,
        "advice": _transfer_advice(scenarios, best, ft) if scenarios else "",
        "comp": "ucl",
    }


def _best_order(ids, by_id):
    """Order a squad as XI (best formation by next-matchday xP) then bench."""
    ps = [by_id[i] for i in ids]
    by = lambda pos: sorted([p for p in ps if p["pos"] == pos], key=lambda p: -p["xp_next"])
    xi = by("GKP")[:1] + by("DEF")[:3] + by("MID")[:2] + by("FWD")[:1]
    rest = sorted(by("DEF")[3:] + by("MID")[2:] + by("FWD")[1:], key=lambda p: -p["xp_next"])
    caps = {"DEF": 5, "MID": 5, "FWD": 3}
    for p in rest:
        if len(xi) >= 11:
            break
        if sum(1 for q in xi if q["pos"] == p["pos"]) < caps[p["pos"]]:
            xi.append(p)
    bench = [p for p in ps if p not in xi]
    bench.sort(key=lambda p: (p["pos"] != "GKP", -p["xp_next"]))
    return [p["id"] for p in xi + bench]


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
