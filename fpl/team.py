"""Your team: squad, selling prices, free transfers, hold/sell verdicts and transfer plans."""
from . import data
from .optimizer import optimise

MAX_FT = 5


def _last_picks(entry_id, gw):
    for g in range(gw, 0, -1):
        try:
            return g, data.entry_picks(entry_id, g)
        except Exception:
            continue
    raise ValueError("Could not load picks for this team")


def latest_picks(entry_id, current_gw):
    """The squad this manager takes into the next gameweek: (gameweek it dates from, picks).

    A Free Hit squad only lasts one week. FPL then puts back the squad and bank from before the chip, so those are
    returned, with "free_hit_gw" set. Points, rank and the active chip still describe the latest gameweek.
    """
    gw, latest = _last_picks(entry_id, current_gw)
    squad_gw, squad = gw, latest
    while squad.get("active_chip") == "freehit" and squad_gw > 1:
        squad_gw, squad = _last_picks(entry_id, squad_gw - 1)
    if squad_gw == gw:
        return gw, latest
    before = squad["entry_history"]
    return squad_gw, {**latest, "picks": squad["picks"], "free_hit_gw": gw,
                      "entry_history": {**latest["entry_history"], "bank": before["bank"], "value": before["value"]}}


def best_order(ids, by_id):
    """Order a squad as XI (best formation by next-gameweek xP) then bench."""
    ps = [by_id[i] for i in ids]
    by = lambda pos: sorted([p for p in ps if p["pos"] == pos], key=lambda p: -p["xp_next"])
    xi = by("GKP")[:1] + by("DEF")[:3] + by("MID")[:2] + by("FWD")[:1]
    rest = sorted(by("DEF")[3:] + by("MID")[2:] + by("FWD")[1:], key=lambda p: -p["xp_next"])
    for p in rest[:4]:  # squads hold at most 5 DEF, 5 MID and 3 FWD, so any four are a legal formation
        xi.append(p)
    bench = [p for p in ps if p not in xi]
    bench.sort(key=lambda p: (p["pos"] != "GKP", -p["xp_next"]))
    return [p["id"] for p in xi + bench]


def free_transfers(history, next_gw):
    """Free transfers available for next_gw (rolls up to MAX_FT; a WC/FH week keeps the saved ones but adds none)."""
    chips = {c["event"]: c["name"] for c in history.get("chips", [])}
    rows = {r["event"]: r for r in history.get("current", [])}
    if not rows:
        return 1
    start = min(rows)
    ft = 1
    for gw in range(start + 1, next_gw):
        r = rows.get(gw)
        if chips.get(gw) in ("wildcard", "freehit"):
            continue
        if r:
            ft = max(ft - r["event_transfers"], 0)
        ft = min(ft + 1, MAX_FT)
    return ft


def selling_prices(entry_id, squad_ids, by_id, started_event, free_hit_gws=()):
    """FPL sells at purchase price + half the rise (rounded down); full drop on falls. Free Hit moves are undone
    after their week, so they never set a purchase price."""
    transfers = [t for t in data.entry_transfers(entry_id) if t["event"] not in free_hit_gws]
    purchase = {}
    for t in sorted(transfers, key=lambda t: t["time"]):
        purchase[t["element_in"]] = t["element_in_cost"]
    out = {}
    for pid in squad_ids:
        now = by_id[pid]["now_cost"]
        bought = purchase.get(pid)
        if bought is None:  # in squad since the start: price at the GW they joined
            hist = data.element_summary(pid).get("history", [])
            first = next((h for h in hist if h["round"] >= started_event), None)
            bought = first["value"] if first else now
        out[pid] = now if now <= bought else bought + (now - bought) // 2
    return out


def _verdict(p, best_alt, bank, sell, weights):
    """Per-player advice comparing their horizon xP against the best affordable like-for-like option."""
    my = sum(x * w for x, w in zip(p["xp"], weights))
    alt = sum(x * w for x, w in zip(best_alt["xp"], weights)) if best_alt else my
    gap = alt - my
    n = len(weights) or 1
    recent_ppg = p["last4_pts"] / 4
    proj_ppg = sum(p["xp"]) / n if p["xp"] else 0
    first3 = sum(p["xp"][:3]) / max(1, len(p["xp"][:3]))
    later = sum(p["xp"][3:]) / max(1, len(p["xp"][3:])) if len(p["xp"]) > 3 else first3
    reasons = []
    if p["chance"] is not None and p["chance"] < 75:
        reasons.append(f"{p['chance']}% chance of playing" + (f" — {p['news']}" if p["news"] else ""))
    if p["g_minus_xg"] <= -1:
        reasons.append(f"underperforming xG by {abs(p['g_minus_xg']):.1f} — goals likely to come")
    if p["g_minus_xg"] >= 2:
        reasons.append(f"overperforming xG by {p['g_minus_xg']:.1f} — expect regression")

    if p["status"] in ("u",) or (p["chance"] == 0 and gap > 2):
        v = "SELL"
        reasons.insert(0, "unavailable")
    elif p["exp_mins"] < 15 and p["now_cost"] <= 45:
        v = "BENCH"
        reasons.insert(0, "non-playing bench fodder — fine as a cheap 4th sub, don't count on minutes")
    elif p["exp_mins"] < 15:
        v = "SELL"
        reasons.insert(0, f"not getting minutes (~{p['exp_mins']:.0f} min/game) — tied-up funds")
    elif gap > 1.5 * n:
        v = "SELL"
        reasons.insert(0, f"{best_alt['name']} projects +{gap:.1f} pts over the horizon")
    elif gap > 0.6 * n:
        v = "WATCH"
        reasons.insert(0, f"{best_alt['name']} projects +{gap:.1f} pts — upgrade if a transfer is spare")
    elif recent_ppg + 1 < proj_ppg:
        v = "HOLD"
        reasons.insert(0, f"poor recent returns ({recent_ppg:.1f} ppg) but projects {proj_ppg:.1f} ppg — underlying stats/fixtures favour keeping")
    else:
        v = "HOLD"
        reasons.insert(0, f"projects {proj_ppg:.1f} ppg, among the best options at this price")
    if later > first3 * 1.25 and v != "SELL":
        reasons.append("fixtures improve later in the window")
    elif first3 > later * 1.25:
        reasons.append("fixtures get tougher later — plan an exit")
    reasons.extend(p.get("flags") or [])
    pt = p.get("price_trend") or {}
    if pt.get("direction") == "fall" and pt.get("eta") in (0, 1):
        reasons.append(f"price drop expected {pt['label'].split(' ', 1)[1]} (−£0.1m) — if you're selling, do it before the update")
    elif pt.get("direction") == "rise" and pt.get("eta") in (0, 1):
        reasons.append(f"price rise expected {pt['label'].split(' ', 1)[1]} — holding protects your team value")
    cong = [f for fl in p["fixtures"] for f in fl if f.get("congested")]
    if cong and p.get("load_label") in ("Rotated under heavy load", "Output drops under heavy load"):
        reasons.append(f"{len(cong)} of the next {len(p['fixtures'])} GWs come right after a midweek/international game — "
                       "this player's 12-month record says that costs minutes or output")
    return {"verdict": v, "gap": round(gap, 2), "alt": best_alt["id"] if best_alt else None, "reasons": reasons}


def analyse(entry_id, model, ft_override=None, hit_cost=4, locked=(), banned=(), with_scenarios=True, opt_players=None,
            max_k=None):
    players = model["players"]
    by_id = {p["id"]: p for p in players}
    weights = model["weights"]
    info = data.entry(entry_id)
    hist = data.entry_history(entry_id)
    gw, picks = latest_picks(entry_id, model["current_gw"] or 1)
    squad_ids = [pk["element"] for pk in picks["picks"]]
    bank = picks["entry_history"]["bank"]
    sell = selling_prices(entry_id, squad_ids, by_id, info.get("started_event", 1),
                          {c["event"] for c in hist.get("chips", []) if c["name"] == "freehit"})
    next_gw = model["gws"][0] if model["gws"] else gw + 1
    ft = ft_override if ft_override is not None else free_transfers(hist, next_gw)
    team_counts = {}
    for i in squad_ids:
        team_counts[by_id[i]["team"]] = team_counts.get(by_id[i]["team"], 0) + 1

    # line-up for the coming gameweek: best legal formation by xP, armband on the top two (not last week's choices)
    order = best_order(squad_ids, by_id)
    slot = {pid: k for k, pid in enumerate(order, start=1)}
    armband = sorted(order[:11], key=lambda i: -by_id[i]["xp_next"])
    squad = []
    for pk in sorted(picks["picks"], key=lambda pk: slot[pk["element"]]):
        p = by_id[pk["element"]]
        budget = sell[p["id"]] + bank
        alts = [q for q in players if q["pos"] == p["pos"] and q["id"] not in squad_ids
                and q["now_cost"] <= budget and q["status"] != "u"
                and (team_counts.get(q["team"], 0) < 3 or q["team"] == p["team"])]
        best = max(alts, key=lambda q: sum(x * w for x, w in zip(q["xp"], weights)), default=None)
        squad.append({**p, "slot": slot[p["id"]], "last_slot": pk["position"], "was_captain": pk["is_captain"],
                      "is_captain": p["id"] == armband[0], "is_vice": p["id"] == armband[1],
                      "sell_price": sell[p["id"]] / 10, **_verdict(p, best, bank, sell, weights)})

    scenarios = []
    # one card per exact transfer count: every free transfer, plus at least one hit (more if asked, max 8)
    max_k = scenario_count(ft, max_k)
    for k in (range(max_k + 1) if with_scenarios else ()):
        r = optimise(opt_players or players, squad_ids, sell, bank, ft, weights, max_transfers=k,
                     hit_cost=hit_cost, locked=locked, banned=banned, exact_transfers=True)
        if r:
            r["max_transfers"] = k
            scenarios.append(r)
    base = scenarios[0]["objective"] if scenarios else 0
    for s in scenarios:
        s["gain"] = round(s["objective"] - base, 2)
        s["pairs"] = _pair(s["out"], s["in"], by_id)
    best = max(scenarios, key=lambda s: s["objective"]) if scenarios else None
    advice = _transfer_advice(scenarios, best, ft)

    return {
        "entry": {"id": entry_id, "name": info.get("name"),
                  "manager": f'{info.get("player_first_name", "")} {info.get("player_last_name", "")}'.strip(),
                  "overall_rank": info.get("summary_overall_rank"), "points": info.get("summary_overall_points"),
                  "gw_points": info.get("summary_event_points"),
                  "leagues": [{"id": l["id"], "name": l["name"], "rank": l.get("entry_rank")}
                              for l in info.get("leagues", {}).get("classic", []) if l.get("league_type") == "x"],
                  "chips_used": [{"name": c["name"], "event": c["event"]} for c in hist.get("chips", [])]},
        "picks_gw": gw, "free_hit_gw": picks.get("free_hit_gw"), "bank": bank / 10, "free_transfers": ft,
        "squad_value": round((sum(sell.values()) + bank) / 10, 1),
        "squad": squad, "scenarios": scenarios, "best": best, "advice": advice,
    }


MAX_SCENARIO = 8


def scenario_count(ft, requested=None):
    """Highest transfer count to show a card for: all free transfers plus one hit, or what the user asked for."""
    k = max(3, ft + 1, requested or 0)
    return min(k, MAX_SCENARIO)


def _pair(out_ids, in_ids, by_id):
    outs = sorted(out_ids, key=lambda i: by_id[i]["pos_id"])
    ins = sorted(in_ids, key=lambda i: by_id[i]["pos_id"])
    return [{"out": o, "in": i} for o, i in zip(outs, ins)]


def _transfer_advice(scenarios, best, ft):
    if not scenarios:
        return "Optimiser failed to find a solution."
    one = next((s for s in scenarios if s["max_transfers"] == 1), None)
    if best["max_transfers"] == 0 or best["gain"] < 0.5:
        return "No transfer clearly improves the team — roll the free transfer." if ft < 5 else \
            "No strong move, but you're at 5 FTs — use one rather than waste it."
    if one and ft < 5 and one["gain"] < 1.5 and best is one:
        return f"Marginal gain (+{one['gain']} xP). Rolling the transfer is reasonable; make it only if you're confident."
    hits = best["hits"]
    msg = f"Make {len(best['in'])} transfer(s) for +{best['gain']} weighted xP"
    return msg + (f" (net of a -{4 * hits} hit)." if hits else ".")
