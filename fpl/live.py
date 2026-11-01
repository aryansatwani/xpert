"""Live gameweek: points, provisional bonus (from live BPS), defensive-contribution thresholds,
auto-subs and a live mini-league table."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from . import data

DC_THRESHOLD = {1: None, 2: 10, 3: 12, 4: 12}


def _live(gw):
    return data._get(f"{data.FPL}/event/{gw}/live/", f"live_{gw}", 60)


def _provisional_bonus(live_elements, fixtures_gw):
    """Top-3 BPS per fixture -> 3/2/1 (ties share), for fixtures whose bonus isn't confirmed yet."""
    by_fix = defaultdict(list)
    for el in live_elements:
        mins = el["stats"]["minutes"]
        for ex in el.get("explain", []):
            if mins > 0:
                by_fix[ex["fixture"]].append((el["stats"]["bps"], el["id"]))
    bonus = {}
    for f in fixtures_gw:
        if not f["started"]:
            continue
        rows = sorted(by_fix.get(f["id"], []), reverse=True)
        # FPL tie rules: tied 1st -> both 3, next gets 1; tied 2nd -> both 2; tied 3rd -> all 1
        slots, i = 0, 0
        while i < len(rows) and slots < 3:
            tied = [r for r in rows[i:] if r[0] == rows[i][0]]
            for _, pid in tied:
                bonus[pid] = (3, 2, 1)[slots]
            slots += len(tied)
            i += len(tied)
    return bonus


def build(boot, entry_id=None, league_id=None):
    gw = next((e["id"] for e in boot["events"] if e["is_current"]), None)
    if not gw:
        return {"error": "No live gameweek."}
    by_id = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    live = _live(gw)
    fx = [f for f in data.fixtures() if f["event"] == gw]
    bonus_confirmed = {f["id"]: f.get("finished") and any(s["identifier"] == "bonus" and (s["h"] or s["a"]) for s in f.get("stats", []))
                       for f in fx}
    prov = _provisional_bonus(live["elements"], [f for f in fx if not bonus_confirmed.get(f["id"])])
    team_done = defaultdict(lambda: True)
    team_started = defaultdict(bool)
    for f in fx:
        for t in (f["team_h"], f["team_a"]):
            team_done[t] = team_done[t] and bool(f["finished"] or f.get("finished_provisional"))
            team_started[t] = team_started[t] or bool(f["started"])

    stats = {}
    for el in live["elements"]:
        e = by_id.get(el["id"])
        if not e:
            continue
        s = el["stats"]
        pb = prov.get(el["id"], 0) if s["bonus"] == 0 else 0
        thr = DC_THRESHOLD[e["element_type"]]
        stats[el["id"]] = {
            "id": el["id"], "name": e["web_name"], "team": teams[e["team"]], "pos": e["element_type"],
            "minutes": s["minutes"], "points": s["total_points"], "bonus": s["bonus"], "prov_bonus": pb,
            "live_points": s["total_points"] + pb, "bps": s["bps"],
            "goals": s["goals_scored"], "assists": s["assists"], "cs": s["clean_sheets"],
            "dc": s.get("defensive_contribution", 0), "dc_threshold": thr,
            "dc_hit": bool(thr and s.get("defensive_contribution", 0) >= thr),
            "status": "done" if team_done[e["team"]] and team_started[e["team"]] else ("playing" if team_started[e["team"]] else "to play"),
            "xgi": float(s.get("expected_goal_involvements") or 0),
        }

    def team_live(picks):
        xi = [p for p in picks["picks"] if p["position"] <= 11]
        bench = [p for p in picks["picks"] if p["position"] > 11]
        chip = picks.get("active_chip")
        used = [dict(p) for p in xi]
        # auto-subs: a starter with 0 mins whose team has finished -> first bench player who played, keeping a valid formation
        if chip != "bboost":
            for i, p in enumerate(used):
                st = stats.get(p["element"])
                if st and st["minutes"] == 0 and st["status"] == "done":
                    for b in bench:
                        bs = stats.get(b["element"])
                        if not bs or bs["minutes"] == 0 or b.get("_used"):
                            continue
                        trial = [q for q in used if q is not p] + [b]
                        cnt = defaultdict(int)
                        for q in trial:
                            cnt[by_id[q["element"]]["element_type"]] += 1
                        if (by_id[b["element"]]["element_type"] == 1) != (by_id[p["element"]]["element_type"] == 1):
                            continue
                        if cnt[2] >= 3 and cnt[3] >= 2 and cnt[4] >= 1:
                            b["_used"] = True
                            used[i] = {**b, "multiplier": p["multiplier"], "is_captain": p["is_captain"], "_sub_for": p["element"]}
                            break
        counted = used + (bench if chip == "bboost" else [])
        total = 0
        rows = []
        for p in picks["picks"]:
            st = stats.get(p["element"], {})
            in_xi = any(q["element"] == p["element"] for q in counted)
            mult = next((q["multiplier"] for q in counted if q["element"] == p["element"]), 0) or (1 if in_xi else 0)
            pts = st.get("live_points", 0) * mult
            total += pts
            rows.append({**st, "slot": p["position"], "multiplier": mult, "is_captain": p["is_captain"],
                         "counted": in_xi, "subbed_in": any(q.get("_sub_for") and q["element"] == p["element"] for q in used)})
        return total - picks["entry_history"].get("event_transfers_cost", 0), rows

    out = {"gw": gw, "fixtures": [{"h": teams[f["team_h"]], "a": teams[f["team_a"]], "hs": f["team_h_score"], "as": f["team_a_score"],
                                   "started": f["started"], "finished": f["finished"] or f.get("finished_provisional"),
                                   "minutes": f["minutes"], "bonus_confirmed": bonus_confirmed.get(f["id"])} for f in fx],
           "average": next(e for e in boot["events"] if e["id"] == gw).get("average_entry_score")}
    out["top_bps"] = sorted([s for s in stats.values() if s["minutes"] > 0], key=lambda s: -s["bps"])[:15]
    out["dc_hits"] = sorted([s for s in stats.values() if s["dc_hit"]], key=lambda s: -s["dc"])[:30]

    if entry_id:
        try:
            pk = data.entry_picks(entry_id, gw)
            pts, rows = team_live(pk)
            eh = pk["entry_history"]
            out["me"] = {"live_points": pts, "official_points": eh["points"], "transfer_cost": eh.get("event_transfers_cost", 0),
                         "chip": pk.get("active_chip"), "players": rows,
                         "total_before": eh["total_points"] - eh["points"], "rank_before": eh.get("overall_rank")}
        except Exception as e:
            out["me_error"] = str(e)

    if league_id:
        try:
            st = data.league_standings(league_id)
            rows = st["standings"]["results"][:50]
            with ThreadPoolExecutor(8) as ex:
                pks = list(ex.map(lambda r: (r, data.entry_picks(r["entry"], gw)), rows))
            table = []
            for r, pk in pks:
                pts, prow = team_live(pk)
                eh = pk["entry_history"]
                cap = next((p for p in prow if p.get("is_captain")), {})
                table.append({"entry": r["entry"], "team": r["entry_name"], "manager": r["player_name"],
                              "live_gw": pts, "live_total": eh["total_points"] - eh["points"] + pts,
                              "chip": pk.get("active_chip"), "captain": cap.get("name"),
                              "played": sum(1 for p in prow if p.get("counted") and p.get("status") != "to play"),
                              "is_me": r["entry"] == entry_id})
            table.sort(key=lambda x: -x["live_total"])
            for i, t in enumerate(table):
                t["live_rank"] = i + 1
            old = {r["entry"]: r["rank"] for r, _ in pks}
            for t in table:
                t["move"] = old.get(t["entry"], t["live_rank"]) - t["live_rank"]
            out["league"] = {"name": st["league"]["name"], "table": table}
        except Exception as e:
            out["league_error"] = str(e)
    return out
