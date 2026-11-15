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
from itertools import permutations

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

    try:
        strat = strategy(model, opt, squad_ids, sell, bank, ft, span, available, {t: solved[t][0] for t in span})
    except Exception as e:  # the per-chip view above still works without it
        print("[chips] strategy failed:", e, flush=True)
        strat = None

    return {"available": available, "window_end": window_end, "weeks": weeks, "recommendations": recs,
            "strategy": strat,
            "has_league": bool(rivals), "next_gw": next_gw,
            "future_sets": [{"chip": CHIP_LABEL.get(c["name"], c["name"]), "start": c["start"], "stop": c["stop"]}
                            for c in model["chips"] if c["start"] > next_gw]}


# ------------------------------------------------------------------ joint chip strategy
WC_BENCH_READY = 0.4   # bench weight for a Wildcard built to be Bench-Boosted soon after
TC_BUY_COST = 4.0      # bringing in a Triple Captain target you don't own: charged as a hit (conservative)
TOP_STRATEGIES = 3


def _week_values(by_id, ids, t):
    """XI + captain points, bench points and captain points for one squad in gameweek index t."""
    squad = [by_id[i] for i in ids if i in by_id]
    xi, bench = best_xi(squad, t)
    cap = max(xi, key=lambda p: p["xp"][t]) if xi else None
    cap_pts = cap["xp"][t] if cap else 0.0
    return {"xi": sum(p["xp"][t] for p in xi) + cap_pts, "bench": sum(p["xp"][t] for p in bench),
            "cap": cap_pts, "cap_id": cap["id"] if cap else None}


def _roll(model, opt, ids, sell, bank, ft, t0):
    """Normal play from gameweek index t0: each week make the transfers (and hits) the optimiser wants, then roll.
    Returns the squad held each week, the moves made, and the state at the start of each week."""
    by_id = {p["id"]: p for p in model["players"]}
    T = len(model["gws"])
    ids, sell = list(ids), dict(sell)
    path, moves, state = {}, {}, {}
    for t in range(t0, T):
        state[t] = (list(ids), dict(sell), bank, ft)
        w = [DECAY ** (k - t) if k >= t else 0.0 for k in range(T)]
        r = opt(model["players"], ids, sell, bank, ft, w, hit_cost=4)
        used = 0
        if r:
            for i in r["in"]:
                sell[i] = by_id[i]["now_cost"]
            ids, bank, used = r["squad"], r["bank_after"], len(r["in"])
            moves[t] = {"out": r["out"], "in": r["in"], "hits": r["hits"]}
        path[t] = list(ids)
        ft = min(5, max(ft - used, 0) + 1)
    return path, moves, state


def strategy(model, opt, squad_ids, sell, bank, ft, span, available, fh_by_t):
    """Plan every available chip together instead of one at a time.

    The squad is simulated forward with normal transfers. For each possible Wildcard week (a plain Wildcard and one
    built with a stronger bench, ready for a Bench Boost) the squad switches to the Wildcard team from then on.
    Bench Boost, Triple Captain and Free Hit are then placed on separate weeks, each valued against the squad you'd
    actually own that week (a Bench Boost after a Wildcard counts the Wildcard bench; a Triple Captain can be a
    player you'd buy for it). Every combination is scored by total expected points; one chip per gameweek.
    """
    by_id = {p["id"]: p for p in model["players"]}
    T = len(model["gws"])
    have = [c for c in ("WC", "FH", "BB", "TC") if c in available]
    if not have or not span:
        return None

    base_path, base_moves, base_state = _roll(model, opt, squad_ids, sell, bank, ft, 0)

    def wc_solve(arg):
        w0, bw = arg
        ids, s, b, _ = base_state[w0]
        w = [DECAY ** (k - w0) if w0 <= k < w0 + WC_SPAN else 0.0 for k in range(T)]
        return arg, opt(model["players"], ids, s, b, 15, w, max_transfers=15, hit_cost=0, bench_weight=bw)

    wc_opts = [(w0, bw) for w0 in span for bw in (0.1, WC_BENCH_READY)] if "WC" in have else []
    with ThreadPoolExecutor(4) as ex:
        wc_res = dict(ex.map(wc_solve, wc_opts))

    base_vals = {t: _week_values(by_id, base_path[t], t) for t in range(T)}
    hits = {t: base_moves.get(t, {}).get("hits", 0) * 4 for t in range(T)}
    paths = {None: (base_path, base_vals)}
    for (w0, bw), r in wc_res.items():
        if not r:
            continue
        p = {t: (base_path[t] if t < w0 else r["squad"]) for t in range(T)}
        v = {t: (base_vals[t] if t < w0 else _week_values(by_id, p[t], t)) for t in range(T)}
        paths[(w0, bw)] = (p, v)

    # best captain in the whole game each week: a Triple Captain target worth buying for
    pool = [p for p in model["players"] if p["status"] != "u"]
    top = {t: max(pool, key=lambda p: p["xp"][t]) for t in span}

    def tc_gain(path, vals, t):
        own = (vals[t]["cap"], vals[t]["cap_id"], False)
        star = top[t]
        if star["id"] not in path[t] and star["xp"][t] - TC_BUY_COST > own[0]:
            return star["xp"][t] - TC_BUY_COST, star["id"], True
        return own

    fh_obj = {t: (r["objective"] if r else None) for t, r in fh_by_t.items()}
    others = [c for c in ("BB", "TC", "FH") if c in have]
    no_chip_total = sum(base_vals[t]["xi"] for t in range(T)) - sum(hits.values())

    plans = []
    for key, (path, vals) in paths.items():
        if "WC" in have and key is None:
            continue  # a Wildcard you hold expires at the window's end, so every plan plays it
        w0 = key[0] if key else None
        base = sum(vals[t]["xi"] for t in range(T)) - sum(hits[t] for t in range(T) if w0 is None or t < w0)
        tc = {t: tc_gain(path, vals, t) for t in span}
        free_weeks = [t for t in span if t != w0]
        for weeks in permutations(free_weeks, len(others)):
            gains, total = {}, base
            for chip, t in zip(others, weeks):
                extra = None
                if chip == "BB":
                    g = vals[t]["bench"]
                elif chip == "TC":
                    g, pid, buy = tc[t]
                    extra = {"player": pid, "buy": buy}
                else:
                    g = max((fh_obj[t] or 0) - vals[t]["xi"], 0.0)
                gains[chip] = (t, g, extra)
                total += g
            plans.append((total, key, gains))

    plans.sort(key=lambda x: -x[0])
    out, seen = [], set()
    for total, key, gains in plans:
        sig = (key[0] if key else None,) + tuple(sorted((c, v[0]) for c, v in gains.items()))
        if sig in seen:
            continue
        seen.add(sig)
        out.append(_describe(model, by_id, total, key, gains, paths[key], base_moves, wc_res.get(key), no_chip_total))
        if len(out) >= TOP_STRATEGIES:
            break

    # where each chip lands when judged alone against today's squad (the per-chip table), for contrast
    isolated = {}
    for chip in others:
        def alone(t):
            if chip == "BB":
                return base_vals[t]["bench"]
            if chip == "TC":
                return tc_gain(base_path, base_vals, t)[0]
            return (fh_obj[t] or 0) - base_vals[t]["xi"]
        isolated[chip] = model["gws"][max(span, key=alone)]
    return {"plans": out, "no_chip_total": round(no_chip_total, 1), "chips": have, "isolated_best_gw": isolated,
            "weeks": [model["gws"][t] for t in range(T)], "wc_span": WC_SPAN, "tc_buy_cost": TC_BUY_COST}


def _describe(model, by_id, total, key, gains, path_vals, base_moves, wc, no_chip_total):
    path, vals = path_vals
    T = len(model["gws"])
    nm = lambda i: by_id[i]["name"]
    w0, bw = key if key else (None, None)
    chip_at = {v[0]: c for c, v in gains.items()}
    if w0 is not None:
        chip_at[w0] = "WC"
    timeline = []
    for t in range(T):
        c = chip_at.get(t)
        row = {"gw": model["gws"][t], "chip": c, "xp": round(vals[t]["xi"], 1), "moves": []}
        if c == "WC" and wc:
            row["moves"] = [{"out": o, "in": i} for o, i in zip(wc["out"], wc["in"])]
        elif (w0 is None or t < w0) and t in base_moves:
            mv = base_moves[t]
            row["moves"] = [{"out": o, "in": i} for o, i in zip(mv["out"], mv["in"])]
            row["hits"] = mv["hits"]
        if c in gains:
            row["chip_gain"] = round(gains[c][1], 1)
        if c == "TC":
            row["chip_player"] = gains["TC"][2]["player"]
            row["tc_buy"] = gains["TC"][2]["buy"]
        if c == "BB":
            row["bench"] = [p["id"] for p in best_xi([by_id[i] for i in path[t]], t)[1]]
        timeline.append(row)

    steps = []
    for t in sorted(chip_at):
        c, gw = chip_at[t], model["gws"][t]
        if c == "WC":
            n = len(wc["in"]) if wc else 0
            steps.append(f"GW{gw} Wildcard ({n} changes{', bench built for Bench Boost' if bw == WC_BENCH_READY else ''})")
        elif c == "BB":
            steps.append(f"GW{gw} Bench Boost (+{gains['BB'][1]:.1f}{', on the Wildcard bench' if w0 is not None and t > w0 else ''})")
        elif c == "TC":
            ex = gains["TC"][2]
            steps.append(f"GW{gw} Triple Captain {'(buy) ' if ex['buy'] else ''}{nm(ex['player'])} (+{gains['TC'][1]:.1f})")
        elif c == "FH":
            steps.append(f"GW{gw} Free Hit (+{gains['FH'][1]:.1f})")
    return {"total": round(total, 1), "gain_vs_no_chips": round(total - no_chip_total, 1),
            "wc_gw": model["gws"][w0] if w0 is not None else None, "wc_bench_ready": bw == WC_BENCH_READY,
            "chips": {c: model["gws"][t] for t, c in chip_at.items()},
            "summary": " -> ".join(steps), "timeline": timeline}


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
