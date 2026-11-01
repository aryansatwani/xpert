"""UCL top 1k: the world leaderboard's top managers (their XIs, captains and chips come with the leaderboard rows),
summarised in the same shape as the FPL top-10k view so the same tab renders it."""
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from fpl import data as fdata

from .leagues import _session


def summarise(rows, by_id):
    n = len(rows)
    if not n:
        return None
    own, cap, eo, chips = Counter(), Counter(), Counter(), Counter()
    pts, transfers = [], []
    for r in rows:
        xi = [int(i) for i in (r.get("userPlayers") or [])]
        c = int(r["mdCaptain"]) if str(r.get("mdCaptain") or "0").isdigit() and int(r["mdCaptain"]) else None
        for i in xi:
            own[i] += 1
            eo[i] += 2 if i == c else 1
        if c:
            cap[c] += 1
        if str(r.get("userWildCard") or "0") not in ("0", ""):
            chips["wildcard"] += 1
        if str(r.get("userLimitless") or "0") not in ("0", ""):
            chips["limitless"] += 1
        try:
            pts.append(float(r.get("overallPoints") or 0))
        except ValueError:
            pass
        if str(r.get("mdTransfers") or "").isdigit():
            transfers.append(int(r["mdTransfers"]))

    def rows_(counter, k=15):
        return [{"id": i, "name": by_id[i]["name"] if i in by_id else str(i), "count": v, "pct": round(100 * v / n, 1)}
                for i, v in counter.most_common(k)]
    pos = lambda i: by_id[i]["pos"] if i in by_id else ""
    ranked = [i for i, _ in own.most_common()]
    xi = [i for i in ranked if pos(i) == "GKP"][:1] + [i for i in ranked if pos(i) == "DEF"][:3] + \
         [i for i in ranked if pos(i) == "MID"][:2] + [i for i in ranked if pos(i) == "FWD"][:1]
    caps = {"DEF": 5, "MID": 5, "FWD": 3}
    for i in ranked:
        if len(xi) >= 11:
            break
        if i not in xi and pos(i) in caps and sum(1 for j in xi if pos(j) == pos(i)) < caps[pos(i)]:
            xi.append(i)
    return {
        "managers": n, "avg_points": round(sum(pts) / len(pts), 1) if pts else None, "avg_value": None, "avg_bank": None,
        "ownership": rows_(own, 40), "captaincy": rows_(cap, 10), "vice": [],
        "eo": [{"id": i, "name": by_id[i]["name"] if i in by_id else str(i), "eo": round(100 * v / n, 1)} for i, v in eo.most_common(40)],
        "eo_map": {i: round(100 * v / n, 1) for i, v in eo.items()}, "own_map": {i: round(100 * v / n, 1) for i, v in own.items()},
        "chips": {k: round(100 * v / n, 1) for k, v in chips.items()},
        "transfers_in": [], "transfers_out": [],
        "avg_transfers": round(sum(transfers) / len(transfers), 2) if transfers else None,
        "hit_takers_pct": None, "rolled_pct": None, "template_squad": xi, "template_xi": xi,
    }


def _team_cached(S, guid, md):
    """A top manager's squad for a locked matchday never changes, so it's cached for good."""
    p = os.path.join(fdata.CACHE_DIR, "ucl", "opp", f"{md}_{guid}.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    t = S.opponent_team(guid, md=md, phase=1)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(t, f)
    return t


def build(email, model, size=1000):
    """World leaderboard top `size` (names/points), then each manager's XI, captain and chips for the last locked matchday."""
    S = _session(email)
    by = {p["id"]: p for p in model["players"]}
    rows, seen = [], set()
    for page in range(1, size // 50 + 1):
        v = S.get("Leaderboard/leaders", optType=1, phaseId=0, matchdayId=0, vPageChunk=50, vPageNo=page, vPageOneChunk=50)
        new = [r for r in (v or {}).get("userInfo") or [] if r["guid"] not in seen]
        if not new:
            break
        for r in new:
            seen.add(r["guid"])
        rows += new
    md = max(1, (model["gws"][0] if model["gws"] else 2) - 1)  # last locked matchday

    def team(r):
        try:
            t = _team_cached(S, r["guid"], md)
        except Exception:
            return None
        pl = t.get("playerid") or []
        r = dict(r)
        r["userPlayers"] = [p["id"] for p in pl if p.get("benchposition") == 0]
        r["mdCaptain"] = str(t.get("captplayerid") or next((p["id"] for p in pl if p.get("iscaptain")), 0))
        r["userWildCard"] = str(t.get("isWildCard") or 0)
        r["userLimitless"] = str(t.get("isLimitless") or 0)
        r["mdTransfers"] = str(t.get("userSubstitutions") or "")
        r["teamValue"] = t.get("teamValue"); r["teamBalance"] = t.get("teamBalance")
        return r
    with ThreadPoolExecutor(6) as ex:
        rows = [r for r in ex.map(team, rows) if r]
    rows.sort(key=lambda r: int(r.get("rankNo") or r.get("rank") or 10 ** 9))
    top100, top1k = rows[:100], rows[:1000]
    return {"gw": md, "top100": summarise(top100, by), "top1k": summarise(top1k, by), "top10k": summarise(top1k, by),
            "experts": [], "overall": {"average": None, "highest": None, "chip_plays": {}, "most_captained": None,
                                       "most_transferred_in": None, "transfers_made": None},
            "sample_note": f"UCL world leaderboard: top {len(top1k)} managers in full (their XI and captain from the latest locked matchday).",
            "comp": "ucl"}
