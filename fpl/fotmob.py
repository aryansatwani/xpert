"""FotMob (unofficial API): squads, injuries, all-competition match logs (club + international, ~12 months)."""
import json
import os
from concurrent.futures import ThreadPoolExecutor

from . import data
from .names import match_team, player_score

BASE = "https://www.fotmob.com/api/data"
PL_LEAGUE_ID = 47
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OVERRIDES = os.path.join(ROOT, "mappings.json")  # {"<fpl id>": <fotmob id>} manual fixes


def league():
    return data._get(f"{BASE}/leagues?id={PL_LEAGUE_ID}", "fotmob/league", 12 * data.HOUR)


def team(tid):
    return data._get(f"{BASE}/teams?id={tid}", f"fotmob/team_{tid}", 6 * data.HOUR)


def player(pid):
    try:
        return data._get(f"{BASE}/playerData?id={pid}", f"fotmob/player_{pid}", 12 * data.HOUR)
    except Exception:
        return None


def _overrides():
    if os.path.exists(OVERRIDES):
        with open(OVERRIDES, encoding="utf-8-sig") as f:
            return {int(k): int(v) for k, v in json.load(f).items()}
    return {}


def load(boot, workers=6):
    """Returns {"teams": {fpl_team_id: team_json}, "players": {fpl_id: {"member":..., "data":...}}, "team_ids": {...}}.
    Never raises: on failure returns empty dicts so the model falls back to Premier League data only."""
    out = {"teams": {}, "players": {}, "team_ids": {}, "ok": False, "error": None}
    try:
        table = league()["table"][0]["data"]["table"]["all"]
        cands = {t["id"]: [t["name"], t.get("shortName", "")] for t in table}
        for t in boot["teams"]:
            fid = match_team(t, cands)
            if fid:
                out["team_ids"][t["id"]] = fid
        with ThreadPoolExecutor(workers) as ex:
            teams = dict(zip(out["team_ids"], ex.map(lambda tid: team(out["team_ids"][tid]), out["team_ids"])))
        out["teams"] = teams

        overrides = _overrides()
        members_by_id = {}
        wanted = {}
        for tid, tj in teams.items():
            members = [m for grp in tj.get("squad", {}).get("squad", []) for m in grp.get("members", [])
                       if m.get("role", {}).get("key") != "coach"]
            for m in members:
                members_by_id[m["id"]] = m
            els = [e for e in boot["elements"] if e["team"] == tid]
            pairs = sorted(((player_score(e, m["name"]), e["id"], m["id"]) for e in els for m in members), reverse=True)
            used_e, used_m = set(), set()
            for score, eid, mid in pairs:  # greedy one-to-one assignment by similarity
                if score < 0.75 or eid in used_e or mid in used_m:
                    continue
                used_e.add(eid); used_m.add(mid)
                wanted[eid] = mid
        wanted.update(overrides)

        with ThreadPoolExecutor(workers) as ex:
            fetched = dict(zip(wanted, ex.map(player, wanted.values())))
        for eid, mid in wanted.items():
            out["players"][eid] = {"id": mid, "member": members_by_id.get(mid, {}), "data": fetched.get(eid)}
        out["ok"] = True
    except Exception as e:
        out["error"] = str(e)
    return out
