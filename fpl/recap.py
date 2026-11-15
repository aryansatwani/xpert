"""Gameweek recap for a mini-league: who won the week, captain calls, bench points left behind, transfer and hit
verdicts, rank movers, differentials, chips - plus your own breakdown against what XPERT advised.

Everything comes from the official FPL API: each manager's picks for the gameweek (which carry their points,
hits and bench points), their transfers, and the final live scores of every player.
"""
from concurrent.futures import ThreadPoolExecutor

from . import data, tracker

CHIP_NAME = {"wildcard": "Wildcard", "freehit": "Free Hit", "bboost": "Bench Boost", "3xc": "Triple Captain",
             "manager": "Assistant Manager"}
MAX_MANAGERS = 50


def finished_gws(boot):
    return [e["id"] for e in boot["events"] if e["finished"]]


def default_gw(boot):
    """The gameweek to recap: the current one once it has started (live, provisional), else the last finished."""
    cur = next((e for e in boot["events"] if e["is_current"]), None)
    if cur:
        return cur["id"]
    done = finished_gws(boot)
    return done[-1] if done else 1


def _scores(gw, finished):
    key, ttl = (f"live_final_{gw}", 30 * 24 * 3600) if finished else (f"live_{gw}", 60)
    live = data._get(f"{data.FPL}/event/{gw}/live/", key, ttl)
    return {el["id"]: el["stats"] for el in live["elements"]}


def _manager(eid, gw, pts, names):
    picks = data.entry_picks(eid, gw)
    eh = picks["entry_history"]
    chip = picks.get("active_chip")
    p = lambda i: (pts.get(i) or {}).get("total_points", 0)
    mins = lambda i: (pts.get(i) or {}).get("minutes", 0)
    xi = [pk for pk in picks["picks"] if pk["multiplier"] > 0]
    cap = next((pk for pk in picks["picks"] if pk["is_captain"]), None)
    vice = next((pk for pk in picks["picks"] if pk["is_vice_captain"]), None)
    # if the captain didn't play, the armband passed to the vice
    armband = cap if cap and mins(cap["element"]) > 0 else (vice if vice and mins(vice["element"]) > 0 else cap)
    mult = 3 if chip == "3xc" else 2
    best = max(xi, key=lambda pk: p(pk["element"]), default=None)
    try:
        trs = [t for t in data.entry_transfers(eid) if t["event"] == gw]
    except Exception:
        trs = []
    cost = eh.get("event_transfers_cost", 0)
    t_in = sum(p(t["element_in"]) for t in trs)
    t_out = sum(p(t["element_out"]) for t in trs)
    return {
        "entry": eid, "picks": [pk["element"] for pk in picks["picks"]], "xi": [pk["element"] for pk in xi],
        "points": eh["points"], "net": eh["points"] - cost, "total": eh["total_points"],
        "total_before": eh["total_points"] - eh["points"] + cost, "hits": cost,
        "bench_points": eh.get("points_on_bench", 0), "chip": CHIP_NAME.get(chip, chip) if chip else None,
        "overall_rank": eh.get("overall_rank"),
        "captain": armband["element"] if armband else None,
        "captain_points": p(armband["element"]) * mult if armband else 0,
        "captain_base": p(armband["element"]) if armband else 0,
        "best_captain": best["element"] if best else None,
        "captain_missed": max(0, (p(best["element"]) - p(armband["element"])) * (mult - 1)) if best and armband else 0,
        "transfers": [{"in": t["element_in"], "out": t["element_out"],
                       "in_points": p(t["element_in"]), "out_points": p(t["element_out"])} for t in trs],
        "transfer_net": t_in - t_out - cost if trs else None,
        "autosubs": [{"in": s["element_in"], "out": s["element_out"]} for s in picks.get("automatic_subs", [])],
    }


def build(league_id, my_entry=None, gw=None, email=None):
    boot = data.bootstrap()
    gw = gw or default_gw(boot)
    ev = next((e for e in boot["events"] if e["id"] == gw), None)
    if not ev:
        return {"error": f"No gameweek {gw}."}
    finished = bool(ev["finished"])
    names = {e["id"]: e["web_name"] for e in boot["elements"]}
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    team_of = {e["id"]: teams[e["team"]] for e in boot["elements"]}
    pts = _scores(gw, finished)
    p = lambda i: (pts.get(i) or {}).get("total_points", 0)

    st = data.league_standings(league_id)
    rows = st["standings"]["results"][:MAX_MANAGERS]
    meta = {r["entry"]: {"team": r["entry_name"], "manager": r["player_name"]} for r in rows}
    ids = list(meta)
    if my_entry and my_entry not in meta:
        try:
            info = data.entry(my_entry)
            meta[my_entry] = {"team": info.get("name"), "manager": f'{info.get("player_first_name", "")} {info.get("player_last_name", "")}'.strip()}
            ids.append(my_entry)
        except Exception:
            pass

    def load(eid):
        try:
            return _manager(eid, gw, pts, names)
        except Exception:
            return None  # joined after this gameweek, or the API refused

    with ThreadPoolExecutor(8) as ex:
        mgrs = [m for m in ex.map(load, ids) if m]
    if not mgrs:
        return {"error": f"No managers in this league have GW{gw} picks yet."}
    for m in mgrs:
        m.update(meta[m["entry"]])
        m["first_name"] = (m["manager"] or m["team"] or "?").split(" ")[0]

    # league table before and after the week
    before = sorted(mgrs, key=lambda m: -m["total_before"])
    after = sorted(mgrs, key=lambda m: -m["total"])
    rank_before = {m["entry"]: i + 1 for i, m in enumerate(before)}
    for i, m in enumerate(after):
        m["rank"] = i + 1
        m["rank_before"] = rank_before[m["entry"]]
        m["move"] = m["rank_before"] - m["rank"]

    n = len(mgrs)
    avg = sum(m["net"] for m in mgrs) / n
    own = {}
    for m in mgrs:
        for i in m["picks"]:
            own[i] = own.get(i, 0) + 1
    started = {}
    for m in mgrs:
        for i in m["xi"]:
            started.setdefault(i, []).append(m["first_name"])

    def award(key, title, m, value, text):
        return {"key": key, "title": title, "entry": m["entry"], "manager": m["manager"], "team": m["team"],
                "value": value, "text": text}

    nm = lambda i: names.get(i, f"#{i}")
    awards = []
    top = max(mgrs, key=lambda m: m["net"])
    awards.append(award("top", "Manager of the week", top, top["net"], f"{top['net']} pts ({top['net'] - avg:+.0f} on the league average)"))
    low = min(mgrs, key=lambda m: m["net"])
    if n > 1:
        awards.append(award("spoon", "Wooden spoon", low, low["net"], f"{low['net']} pts"))
    cap_best = max(mgrs, key=lambda m: m["captain_points"])
    awards.append(award("cap", "Captain fantastic", cap_best, cap_best["captain_points"],
                        f"{nm(cap_best['captain'])} returned {cap_best['captain_points']} with the armband"))
    cap_worst = max(mgrs, key=lambda m: (m["captain_missed"], -m["captain_base"]))
    if cap_worst["captain_missed"] > 0:
        awards.append(award("capfail", "Armband fail", cap_worst, cap_worst["captain_missed"],
                            f"{nm(cap_worst['captain'])} ({cap_worst['captain_base']}) over {nm(cap_worst['best_captain'])} "
                            f"cost {cap_worst['captain_missed']} pts"))
    benchers = [m for m in mgrs if m["chip"] != "Bench Boost"]
    if benchers:
        b = max(benchers, key=lambda m: m["bench_points"])
        if b["bench_points"] >= 6:
            awards.append(award("bench", "Bench of shame", b, b["bench_points"], f"{b['bench_points']} pts left on the bench"))
    movers = [m for m in mgrs if m["transfer_net"] is not None]
    if movers:
        g = max(movers, key=lambda m: m["transfer_net"])
        if g["transfer_net"] > 0:
            best_t = max(g["transfers"], key=lambda t: t["in_points"] - t["out_points"])
            awards.append(award("tgenius", "Transfer genius", g, g["transfer_net"],
                                f"{nm(best_t['out'])} → {nm(best_t['in'])}; {g['transfer_net']:+d} net of hits"))
        d = min(movers, key=lambda m: m["transfer_net"])
        if d["transfer_net"] < 0 and d is not g:
            awards.append(award("tflop", "Transfer flop", d, d["transfer_net"],
                                f"{d['transfer_net']:+d} after {'a −' + str(d['hits']) + ' hit' if d['hits'] else 'free transfers'}"))
    if n > 2:
        up = max(mgrs, key=lambda m: m["move"])
        if up["move"] > 0:
            awards.append(award("climb", "Biggest climber", up, up["move"], f"{up['rank_before']} → {up['rank']}"))
        down = min(mgrs, key=lambda m: m["move"])
        if down["move"] < 0:
            awards.append(award("fall", "Biggest faller", down, down["move"], f"{down['rank_before']} → {down['rank']}"))
    # differential: the best-scoring starter owned by only one manager in the league
    diffs = [(p(i), i, who[0]) for i, who in started.items() if len(who) == 1 and own.get(i, 0) == 1 and n > 2]
    if diffs:
        sc, pid, who = max(diffs)
        if sc >= 6:
            m = next(x for x in mgrs if pid in x["xi"])
            awards.append(award("diff", "Differential hero", m, sc, f"{nm(pid)} ({team_of.get(pid)}) scored {sc}, owned by nobody else"))

    caps = {}
    for m in mgrs:
        if m["captain"]:
            caps[m["captain"]] = caps.get(m["captain"], 0) + 1
    template = sorted(own.items(), key=lambda x: -x[1])[:5]
    chips = [{"manager": m["manager"], "team": m["team"], "chip": m["chip"], "points": m["net"]} for m in mgrs if m["chip"]]

    me = next((m for m in mgrs if m["entry"] == my_entry), None)
    mine = _my_breakdown(me, gw, email, p, nm, avg) if me else None

    # one-paragraph write-up for the card / WhatsApp
    lead = f"GW{gw}{'' if finished else ' (live)'} in {st['league']['name']}: {top['first_name']} topped the week with {top['net']}"
    lines = [lead + f", league average {avg:.0f}."]
    for a in awards[1:]:
        lines.append(f"{a['title']}: {a['manager'].split(' ')[0]} — {a['text']}.")
    if template:
        tp, tn = template[0]
        lines.append(f"Most owned: {nm(tp)} ({tn}/{n}), scored {p(tp)}.")
    leader = after[0]
    lines.append(f"Leader: {leader['first_name']} on {leader['total']}" +
                 (f", {leader['total'] - after[1]['total']} clear of {after[1]['first_name']}." if n > 1 else "."))

    return {
        "gw": gw, "finished": finished, "gws": finished_gws(boot) + ([gw] if not finished else []),
        "league": {"id": league_id, "name": st["league"]["name"]}, "managers_shown": n,
        "truncated": bool(st["standings"].get("has_next")) or len(st["standings"]["results"]) > MAX_MANAGERS,
        "average": round(avg, 1), "highest_overall": ev.get("highest_score"), "overall_average": ev.get("average_entry_score"),
        "table": [{k: m[k] for k in ("entry", "team", "manager", "net", "points", "hits", "total", "rank", "rank_before",
                                     "move", "captain", "captain_points", "bench_points", "chip", "transfer_net")}
                  for m in after],
        "awards": awards,
        "captaincy": [{"id": i, "name": nm(i), "count": c, "points": p(i)} for i, c in sorted(caps.items(), key=lambda x: -x[1])],
        "template": [{"id": i, "name": nm(i), "owned": c, "points": p(i)} for i, c in template],
        "chips": chips, "me": mine, "summary": "\n".join(lines),
    }


def _my_breakdown(me, gw, email, p, nm, avg):
    out = {"entry": me["entry"], "net": me["net"], "rank": me["rank"], "move": me["move"], "vs_avg": round(me["net"] - avg, 1),
           "captain": nm(me["captain"]) if me["captain"] else None, "captain_points": me["captain_points"],
           "best_captain": nm(me["best_captain"]) if me["best_captain"] else None, "captain_missed": me["captain_missed"],
           "bench_points": me["bench_points"], "hits": me["hits"], "chip": me["chip"],
           "transfers": [{**t, "in_name": nm(t["in"]), "out_name": nm(t["out"])} for t in me["transfers"]],
           "transfer_net": me["transfer_net"], "autosubs": [{"in": nm(s["in"]), "out": nm(s["out"])} for s in me["autosubs"]]}
    # what XPERT advised before the deadline, scored on what happened
    rec = tracker._read(f"{tracker._dir('fpl')}/gw{gw}_user_{tracker.user_key(email)}.json") if email else None
    if rec and rec.get("xi"):
        cap = rec.get("captain")
        xi_pts = sum(p(i) for i in rec["xi"]) + (p(cap) if cap else 0)
        out["xpert"] = {
            "xi_points": xi_pts, "captain": nm(cap) if cap else None, "captain_points": p(cap) * 2 if cap else None,
            "projected": rec.get("xi_xp"),
            "transfers": [{"out": nm(t["out"]), "in": nm(t["in"]), "gain": p(t["in"]) - p(t["out"])} for t in rec.get("transfers", [])],
            "advice": rec.get("advice"),
            "note": "XPERT's XI + captain on actual scores, before any hits or auto-subs",
        }
    return out
