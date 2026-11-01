"""Chip planner: when to play Wildcard, Free Hit, Bench Boost and Triple Captain, and how.

For every gameweek still inside the current chip window we simulate each chip with the squad optimiser:
  * Triple Captain - extra captain points: best captain in your XI (and best target overall)
  * Bench Boost    - bench points of your squad, and of a squad prepared with your free transfers
  * Free Hit       - best one-week squad on your budget minus your current XI that week
  * Wildcard       - best squad held over the following 6 GWs vs the best you can do with normal transfers
Mini-league edge discounts each gain by how likely rivals holding the same chip are to play it in the
same week (rivals cluster on the obviously best weeks), so less crowded weeks can win on differential.
"""
from concurrent.futures import ThreadPoolExecutor

from .optimizer import CHIP_POOL, optimise
from .rivals import CHIP_LABEL, chips_left

WC_SPAN = 6
DECAY = 0.9
LABEL_NAME = {"WC": "Wildcard", "FH": "Free Hit", "BB": "Bench Boost", "TC": "Triple Captain"}


def best_xi(squad, t):
    """Optimal XI for gameweek index t under FPL formation rules (greedy is exact here)."""
    by = {pos: sorted([p for p in squad if p["pos"] == pos], key=lambda p: -p["xp"][t]) for pos in ("GKP", "DEF", "MID", "FWD")}
    xi = by["GKP"][:1] + by["DEF"][:3] + by["MID"][:2] + by["FWD"][:1]
    rest = sorted(by["DEF"][3:5] + by["MID"][2:5] + by["FWD"][1:3], key=lambda p: -p["xp"][t])
    xi += rest[:4]
    bench = [p for p in squad if p not in xi]
    return xi, bench


def _dgw_bgw(model, t):
    gw = model["gws"][t]
    counts = {tid: len(model["fixtures"][tid][gw]) for tid in model["fixtures"]}
    return sum(1 for c in counts.values() if c >= 2), sum(1 for c in counts.values() if c == 0)


def _edge(gains, share_with_chip):
    """Mini-league edge. Chip points are ground gained on every rival who isn't chipping that week, so the
    only offset is a rival playing the same chip the same week. Each holding rival plays it once in the window,
    clustering on the obviously best weeks: P(rival plays week t) = gain_t^2 / sum(gain^2)."""
    pos = [max(g, 0) for g in gains]
    tot = sum(g * g for g in pos) or 1
    return [round(g * (1 - share_with_chip * g * g / tot), 2) for g in pos]


def plan(model, team_analysis, league=None):
    players = model["players"]
    by_id = {p["id"]: p for p in players}
    T = len(model["gws"])
    squad_ids = [p["id"] for p in team_analysis["squad"]]
    squad = [by_id[i] for i in squad_ids]
    sell = {p["id"]: round(p["sell_price"] * 10) for p in team_analysis["squad"]}
    bank = round(team_analysis["bank"] * 10)
    ft = team_analysis["free_transfers"]
    from . import data
    hist = data.entry_history(team_analysis["entry"]["id"])
    available = chips_left(model, hist)
    next_gw = model["gws"][0]
    windows = [c for c in model["chips"] if c["start"] <= next_gw <= c["stop"]]
    window_end = min([c["stop"] for c in windows] or [model["gws"][-1]])
    span = [t for t, g in enumerate(model["gws"]) if g <= window_end]

    rivals = [m for m in (league or {}).get("managers", []) if not m.get("is_me")]
    eo = (league or {}).get("eo", {})

    def share(chip):
        if not rivals:
            return 0.0
        return sum(1 for m in rivals if chip in (m.get("chips_left") or [])) / len(rivals)

    def opt(*a, **k):
        return optimise(*a, pool_sizes=CHIP_POOL, **k)

    def solve_week(t):
        w1 = [1.0 if k == t else 0.0 for k in range(T)]
        fh = opt(players, squad_ids, sell, bank, 15, w1, max_transfers=15, hit_cost=0, bench_weight=0.0)
        bb = opt(players, squad_ids, sell, bank, ft, w1, max_transfers=ft, hit_cost=0, bench_weight=1.0) if ft > 0 else None
        w = [DECAY ** (k - t) if t <= k < t + WC_SPAN else 0.0 for k in range(T)]
        wc = opt(players, squad_ids, sell, bank, 15, w, max_transfers=15, hit_cost=0)
        normal = opt(players, squad_ids, sell, bank, min(5, ft + t), w, hit_cost=4)
        return fh, bb, wc, normal

    with ThreadPoolExecutor(4) as ex:
        solved = dict(zip(span, ex.map(solve_week, span)))

    weeks = []
    for t in span:
        xi, bench = best_xi(squad, t)
        cap = max(xi, key=lambda p: p["xp"][t])
        xi_pts = sum(p["xp"][t] for p in xi) + cap["xp"][t]
        best_any = max((p for p in players if p["status"] != "u"), key=lambda p: p["xp"][t])
        dgw, bgw = _dgw_bgw(model, t)
        fh, bb_prep, wc, normal = solved[t]
        bb_prep_gain = None
        if bb_prep:
            prep_squad = [by_id[i] for i in bb_prep["squad"]]
            _, prep_bench = best_xi(prep_squad, t)
            bb_prep_gain = sum(p["xp"][t] for p in prep_bench)

        weeks.append({
            "gw": model["gws"][t], "t": t, "dgw_teams": dgw, "bgw_teams": bgw,
            "xi_pts": round(xi_pts, 2),
            "tc": {"gain": round(cap["xp"][t], 2), "player": cap["id"], "eo": eo.get(cap["id"]),
                   "best_any": best_any["id"], "best_any_xp": round(best_any["xp"][t], 2),
                   "fixtures": cap["fixtures"][t]},
            "bb": {"gain": round(sum(p["xp"][t] for p in bench), 2), "bench": [p["id"] for p in bench],
                   "prepared_gain": round(bb_prep_gain, 2) if bb_prep_gain is not None else None,
                   "prepared_in": bb_prep["in"] if bb_prep else [], "prepared_out": bb_prep["out"] if bb_prep else []},
            "fh": {"gain": round((fh["objective"] if fh else xi_pts) - xi_pts, 2),
                   "xi": fh["xi_next"] if fh else [], "bench": fh["bench_next"] if fh else [],
                   "captain": fh["captains"][0] if fh else None,
                   "xp": {i: round(by_id[i]["xp"][t], 2) for i in (fh["squad"] if fh else [])}},
            # Wildcard: squad held for the following WC_SPAN GWs vs the best normal-transfer plan
            "wc": {"gain": round((wc["objective"] if wc else 0) - (normal["objective"] if normal else 0), 2),
                   "in": wc["in"] if wc else [], "out": wc["out"] if wc else [],
                   "squad": wc["squad"] if wc else [], "span": min(WC_SPAN, T - t)},
        })

    recs = []
    for code in ("WC", "FH", "BB", "TC"):
        key = code.lower()
        gains = [wk[key]["gain"] if code != "BB" else max(wk["bb"]["gain"], wk["bb"]["prepared_gain"] or 0)
                 for wk in weeks]
        edges = _edge(gains, share(code))
        for wk, g, e in zip(weeks, gains, edges):
            wk[key]["value"] = round(g, 2)
            wk[key]["edge"] = e
        have = code in available
        order = sorted(range(len(weeks)), key=lambda i: -(edges[i] if league else gains[i]))
        best = weeks[order[0]] if order else None
        recs.append({
            "chip": code, "name": LABEL_NAME[code], "available": have,
            "best_gw": best["gw"] if best else None,
            "gain": best[key]["value"] if best else None, "edge": best[key]["edge"] if best else None,
            "alternatives": [{"gw": weeks[i]["gw"], "gain": weeks[i][key]["value"], "edge": weeks[i][key]["edge"]}
                             for i in order[1:4]],
            "rivals_holding": round(share(code) * 100) if rivals else None,
            "advice": (_advice(code, best, weeks, have, by_id, window_end) + _spread_note(gains, best[key]["value"]))
            if best else "No gameweeks in range.",
        })

    return {"available": available, "window_end": window_end, "weeks": weeks, "recommendations": recs,
            "has_league": bool(rivals), "next_gw": next_gw,
            "future_sets": [{"chip": CHIP_LABEL.get(c["name"], c["name"]), "start": c["start"], "stop": c["stop"]}
                            for c in model["chips"] if c["start"] > next_gw]}


def _spread_note(gains, best):
    med = sorted(gains)[len(gains) // 2] if gains else 0
    if best - med < 1.5:
        return f" Little separates the weeks (best {best:.1f} vs typical {med:.1f}) — no rush; wait for doubles/blanks or injuries."
    return f" That's {best - med:.1f} pts better than a typical week in the window."


def _advice(code, wk, weeks, have, by_id, window_end):
    nm = lambda i: by_id[i]["name"]
    gw = wk["gw"]
    any_dgw = any(w["dgw_teams"] for w in weeks)
    pre = "" if have else "(Already used in this window.) "
    if code == "TC":
        p = by_id[wk["tc"]["player"]]
        txt = f"{pre}GW{gw}: triple-captain {p['name']} ({wk['tc']['gain']:.1f} xP)"
        if wk["tc"]["best_any"] != p["id"]:
            txt += f"; the strongest TC target that week is {nm(wk['tc']['best_any'])} ({wk['tc']['best_any_xp']:.1f} xP) if you bring them in"
        return txt + (". Doubles get confirmed later in the season — the best TC weeks are usually DGWs." if not any_dgw else ".")
    if code == "BB":
        txt = f"{pre}GW{gw}: your bench projects {wk['bb']['gain']:.1f} xP"
        if wk["bb"]["prepared_gain"] and wk["bb"]["prepared_gain"] > wk["bb"]["gain"] + 0.5:
            moves = ", ".join(f"{nm(o)} → {nm(i)}" for o, i in zip(wk["bb"]["prepared_out"], wk["bb"]["prepared_in"]))
            txt += f", {wk['bb']['prepared_gain']:.1f} xP if you prepare with {moves}"
        return txt + ". Best saved for a double gameweek where all 15 play twice." if not any_dgw else txt + "."
    if code == "FH":
        cap = nm(wk["fh"]["captain"]) if wk["fh"]["captain"] else "-"
        txt = f"{pre}GW{gw}: a one-week Free Hit squad beats your XI by {wk['fh']['gain']:.1f} xP (captain {cap})"
        if wk["bgw_teams"]:
            txt += f"; {wk['bgw_teams']} teams blank that week"
        if wk["fh"]["gain"] < 8:
            txt += ". Gain is small — keep it for a big blank or double gameweek"
        return txt + "."
    if code == "WC":
        txt = f"{pre}Wildcard in GW{gw} gains {wk['wc']['gain']:.1f} weighted xP over the next {wk['wc']['span']} GWs versus normal transfers"
        txt += f" ({len(wk['wc']['in'])} changes)"
        if wk["wc"]["gain"] < 10:
            txt += ". That's modest — your squad is close to optimal; hold it until injuries or fixture swings stack up"
        return txt + f". Must be played by GW{window_end}."
    return ""
