"""Mini-league opponent watch: effective ownership, threats, differentials, projected gaps."""
from concurrent.futures import ThreadPoolExecutor

from . import data
from .team import latest_picks


def _team_xp(picks, by_id, gw_index):
    """Projected points for a rival's current XI with their current captain (assumes no changes)."""
    total = 0.0
    for pk in picks:
        if pk["position"] > 11:
            continue
        p = by_id.get(pk["element"])
        if not p or gw_index >= len(p["xp"]):
            continue
        total += p["xp"][gw_index] * (2 if pk["is_captain"] else 1)
    return total


CHIP_LABEL = {"wildcard": "WC", "freehit": "FH", "bboost": "BB", "3xc": "TC"}


def chips_left(model, hist):
    """Chips still playable: each chip has a window (e.g. one set per half-season)."""
    next_gw = model["gws"][0] if model["gws"] else 39
    windows = [dict(c) for c in model["chips"]]
    for used in (hist or {}).get("chips", []):
        for w in windows:
            if w["name"] == used["name"] and w["start"] <= used["event"] <= w["stop"] and not w.get("used"):
                w["used"] = True
                break
    return [CHIP_LABEL.get(w["name"], w["name"]) for w in windows
            if not w.get("used") and w["start"] <= next_gw <= w["stop"]]


def analyse(league_id, my_entry, model, max_rivals=30):
    by_id = {p["id"]: p for p in model["players"]}
    st = data.league_standings(league_id)
    league_name = st["league"]["name"]
    rows = st["standings"]["results"][:max_rivals]
    ids = [r["entry"] for r in rows]
    if my_entry and my_entry not in ids:
        ids.append(my_entry)
    cur = model["current_gw"] or 1

    def load(eid):
        try:
            gw, pk = latest_picks(eid, cur)
            hist = data.entry_history(eid)
            return eid, pk, hist
        except Exception:
            return eid, None, None

    with ThreadPoolExecutor(8) as ex:
        loaded = {eid: (pk, hist) for eid, pk, hist in ex.map(load, ids)}

    meta = {r["entry"]: r for r in rows}
    managers = []
    for eid in ids:
        pk, hist = loaded[eid]
        if not pk:
            continue
        r = meta.get(eid, {})
        picks = pk["picks"]
        cap = next((p["element"] for p in picks if p["is_captain"]), None)
        used = [c["name"] for c in (hist or {}).get("chips", [])]
        managers.append({
            "entry": eid, "team": r.get("entry_name", "You"), "manager": r.get("player_name", ""),
            "rank": r.get("rank"), "total": r.get("total", pk["entry_history"]["total_points"]),
            "gw_points": r.get("event_total", pk["entry_history"]["points"]),
            "captain": cap, "active_chip": pk.get("active_chip"),
            "chips_used": used,
            "bank": pk["entry_history"]["bank"] / 10, "value": pk["entry_history"]["value"] / 10,
            "xi": [p["element"] for p in picks if p["position"] <= 11],
            "bench": [p["element"] for p in picks if p["position"] > 11],
            "xp_next": round(_team_xp(picks, by_id, 0), 2),
            "xp_horizon": round(sum(_team_xp(picks, by_id, i) for i in range(len(model["gws"]))), 2),
            "is_me": eid == my_entry,
        })

    rivals = [m for m in managers if not m["is_me"]]
    me = next((m for m in managers if m["is_me"]), None)
    n = len(rivals) or 1

    # effective ownership among rivals (captaincy counts double)
    eo = {}
    for m in rivals:
        for pid in m["xi"]:
            eo[pid] = eo.get(pid, 0) + (2 if pid == m["captain"] else 1)
    eo = {pid: v / n for pid, v in eo.items()}

    my_mult = {}
    if me:
        for pid in me["xi"]:
            my_mult[pid] = 2 if pid == me["captain"] else 1
        for pid in me["bench"]:
            my_mult.setdefault(pid, 0)

    def row(pid, net):
        p = by_id[pid]
        return {"id": pid, "name": p["name"], "team": p["team_short"], "pos": p["pos"], "price": p["price"],
                "eo": round(eo.get(pid, 0) * 100, 1), "mine": my_mult.get(pid, 0),
                "xp_next": p["xp_next"], "xp_total": p["xp_total"], "swing_next": round(net, 2)}

    allp = set(eo) | set(my_mult)
    swings = [row(pid, (my_mult.get(pid, 0) - eo.get(pid, 0)) * by_id[pid]["xp_next"]) for pid in allp if pid in by_id]
    threats = sorted([s for s in swings if s["swing_next"] < 0], key=lambda s: s["swing_next"])[:12]
    differentials = sorted([s for s in swings if s["swing_next"] > 0], key=lambda s: -s["swing_next"])[:12]

    if me:
        mine = set(me["xi"]) | set(me["bench"])
        for m in rivals:
            theirs = set(m["xi"]) | set(m["bench"])
            m["gap"] = m["total"] - me["total"]
            m["shared"] = len(mine & theirs)
            m["their_unique"] = [by_id[i]["name"] for i in m["xi"] if i not in mine and i in by_id]
            m["my_unique"] = [by_id[i]["name"] for i in me["xi"] if i not in theirs and i in by_id]
            m["proj_gap_next"] = round(m["xp_next"] - me["xp_next"], 2)
            m["proj_gap_horizon"] = round(m["xp_horizon"] - me["xp_horizon"], 2)
            m["chips_left"] = chips_left(model, loaded[m["entry"]][1])
        me["chips_left"] = chips_left(model, loaded[me["entry"]][1])

    for m in managers:
        m["captain_name"] = by_id[m["captain"]]["name"] if m["captain"] in by_id else None

    strategy = None
    if me:
        above = [m for m in rivals if m["total"] > me["total"]]
        if not above:
            strategy = "You lead the league — prioritise covering high-EO threats (shield), avoid risky differentials."
        else:
            leader_gap = max(m["total"] for m in above) - me["total"]
            remaining = 38 - (model["current_gw"] or 0)
            if leader_gap > 6 * max(remaining, 1) / 4:
                strategy = f"{leader_gap} pts behind the leader with {remaining} GWs left — lean into differentials and captain away from the template."
            else:
                strategy = f"{leader_gap} pts off top — within reach. Cover the biggest threats, add 1–2 high-xP differentials."

    return {"league": {"id": league_id, "name": league_name}, "managers": managers, "me": me,
            "threats": threats, "differentials": differentials, "strategy": strategy,
            "eo": {pid: round(v * 100, 1) for pid, v in eo.items()}}
