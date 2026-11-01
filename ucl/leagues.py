"""UCL mini-leagues and leaderboards, from your own signed-in UEFA session.

The league table already lists every manager's starting XI, captain and chips, so one request per league
gives everything the opponent watch needs (same output shape as the FPL mini-league, so the same tab renders it).
"""
from collections import Counter

from . import account


def _session(email):
    s = account.load(email)
    if not s or not s.get("guid"):
        raise PermissionError("Connect your UEFA account first (python connect_uefa.py your@email).")
    return account.Session(s)


def my_leagues(email):
    S = _session(email)
    priv = S.private_leagues() or {}
    rows = [{"id": l["userLeagueId"], "name": l["leagueName"], "members": l.get("totalMembers"),
             "rank": (l.get("members") or [{}])[0].get("rank")} for l in priv.get("current") or []]
    pub = S.public_leagues() or []
    world = next((p for p in pub if str(p.get("typeId")) == "1"), None)
    return {"leagues": rows, "world_rank": world.get("rank") if world else None,
            "world_players": world.get("totUserCntNew") if world else None, "guid": S.guid}


def _rows(table):
    return list(table.get("rest") or []) + ([table["self"]] if isinstance(table.get("self"), dict) else [])


def league(email, league_id, model):
    S = _session(email)
    by = {p["id"]: p for p in model["players"]}
    table = S.league_table(league_id, page=1, chunk=50)
    seen, managers = set(), []
    for r in _rows(table):
        if r.get("guid") in seen:
            continue
        seen.add(r.get("guid"))
        xi = [int(i) for i in (r.get("userPlayers") or [])]
        cap = int(r["mdCaptain"]) if str(r.get("mdCaptain") or "0").isdigit() and int(r["mdCaptain"]) else None
        xp = lambda t: sum(by[i]["xp"][t] for i in xi if i in by and t < len(by[i]["xp"])) + (by[cap]["xp"][t] if cap in by and t < len(by[cap]["xp"]) else 0)
        chips_used = [n for n, k in (("WC", "userWildCard"), ("LIM", "userLimitless")) if str(r.get(k) or "0") not in ("0", "")]
        managers.append({
            "entry": r["guid"], "team": r.get("teamName"), "manager": r.get("fullName"),
            "rank": int(r.get("rankNo") or r.get("rank") or 0) or None, "total": int(float(r.get("overallPoints") or 0)),
            "gw_points": r.get("currentGamedayPoints") or "", "captain": cap,
            "captain_name": by[cap]["name"] if cap in by else None, "active_chip": None,
            "chips_used": chips_used, "chips_left": [c for c in ("WC", "LIM") if c not in chips_used],
            "bank": 0.0, "value": 0.0, "xi": xi, "bench": [],
            "xp_next": round(xp(0), 2) if model["gws"] else 0,
            "xp_horizon": round(sum(xp(t) for t in range(len(model["gws"]))), 2),
            "is_me": r.get("guid") == S.guid, "overall_rank": r.get("overAllRank"),
            "transfers": r.get("mdTransfers"), "top_performer": r.get("topPerformer"),
        })
    me = next((m for m in managers if m["is_me"]), None)
    rivals = [m for m in managers if not m["is_me"]]
    n = len(rivals) or 1
    eo = Counter()
    for m in rivals:
        for i in m["xi"]:
            eo[i] += 2 if i == m["captain"] else 1
    eo = {i: v / n for i, v in eo.items()}
    my_mult = {i: (2 if me and i == me["captain"] else 1) for i in (me["xi"] if me else [])}

    def row(pid, net):
        p = by[pid]
        return {"id": pid, "name": p["name"], "team": p["team_short"], "pos": p["pos"], "price": p["price"],
                "eo": round(eo.get(pid, 0) * 100, 1), "mine": my_mult.get(pid, 0), "xp_next": p["xp_next"],
                "xp_total": p["xp_total"], "swing_next": round(net, 2)}
    swings = [row(pid, (my_mult.get(pid, 0) - eo.get(pid, 0)) * by[pid]["xp_next"]) for pid in set(eo) | set(my_mult) if pid in by]
    if me:
        mine = set(me["xi"])
        for m in rivals:
            theirs = set(m["xi"])
            m["gap"] = m["total"] - me["total"]
            m["shared"] = len(mine & theirs)
            m["their_unique"] = [by[i]["name"] for i in m["xi"] if i not in mine and i in by]
            m["my_unique"] = [by[i]["name"] for i in me["xi"] if i not in theirs and i in by]
            m["proj_gap_next"] = round(m["xp_next"] - me["xp_next"], 2)
            m["proj_gap_horizon"] = round(m["xp_horizon"] - me["xp_horizon"], 2)
    strategy = None
    if me and rivals:
        above = [m for m in rivals if m["total"] > me["total"]]
        strategy = ("You lead the league — cover the most-owned picks and avoid risky differentials." if not above else
                    f"{max(m['total'] for m in above) - me['total']} pts off top — cover the biggest threats and add 1–2 high-xP differentials.")
    return {"league": {"id": league_id, "name": table.get("leagueName")}, "managers": managers, "me": me,
            "threats": sorted([s for s in swings if s["swing_next"] < 0], key=lambda s: s["swing_next"])[:12],
            "differentials": sorted([s for s in swings if s["swing_next"] > 0], key=lambda s: -s["swing_next"])[:12],
            "strategy": strategy, "eo": {pid: round(v * 100, 1) for pid, v in eo.items()}, "comp": "ucl",
            "note": "XIs and captains are as of the latest locked matchday; bench and bank aren't shown by UEFA."}
