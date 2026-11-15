"""Past seasons: a player's FPL career, season leaderboards from the FPL archive, and a manager's own history.

Sources: the official FPL API (element-summary history_past, entry history) and the vaastav FPL archive on GitHub
(players_raw.csv per season, back to 2016/17), cached for a month by fpl.managers.
"""
from . import data
from .managers import _vaastav

POS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
FIRST_ARCHIVE = 2016
CHIP_NAME = {"wildcard": "Wildcard", "freehit": "Free Hit", "bboost": "Bench Boost", "3xc": "Triple Captain",
             "manager": "Assistant Manager"}


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def season_label(start):
    return f"{start}/{str(start + 1)[2:]}"


def parse_season(text, current):
    """'2023/24', '23/24', '2023-24', '2023', 'last season', 'two seasons ago' -> starting year, or None."""
    import re
    t = (text or "").lower()
    if "last season" in t or "previous season" in t:
        return current - 1
    if "two seasons ago" in t or "2 seasons ago" in t:
        return current - 2
    if "this season" in t:
        return current
    m = re.search(r"(20\d\d)\s*[/-]\s*(\d\d)", t) or re.search(r"\b(\d\d)\s*/\s*(\d\d)\b", t)
    if m:
        y = int(m.group(1))
        return y if y > 2000 else 2000 + y
    m = re.search(r"\b(20\d\d)\b", t)
    if m:
        return int(m.group(1))
    return None


def player_history(pid, boot=None):
    boot = boot or data.bootstrap()
    el = next((e for e in boot["elements"] if e["id"] == pid), None)
    if not el:
        return {"error": "Unknown player."}
    s = data.element_summary(pid)
    past = [{"season": h["season_name"], "points": h["total_points"], "minutes": h["minutes"],
             "goals": h["goals_scored"], "assists": h["assists"], "clean_sheets": h["clean_sheets"],
             "bonus": h["bonus"], "xg": _f(h.get("expected_goals")), "xa": _f(h.get("expected_assists")),
             "price_start": h["start_cost"] / 10, "price_end": h["end_cost"] / 10,
             "pts_per_90": round(h["total_points"] / h["minutes"] * 90, 2) if h["minutes"] else None}
            for h in s.get("history_past", [])]
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    this = [{"gw": h["round"], "opp": teams.get(h["opponent_team"]), "home": h["was_home"], "minutes": h["minutes"],
             "points": h["total_points"], "goals": h["goals_scored"], "assists": h["assists"], "bonus": h["bonus"]}
            for h in s.get("history", [])]
    return {"name": el["web_name"], "team": teams.get(el["team"]), "pos": POS[el["element_type"]],
            "past_seasons": past, "this_season": {"points": el["total_points"], "minutes": el["minutes"],
                                                  "goals": el["goals_scored"], "assists": el["assists"],
                                                  "by_gameweek": this[-10:]}}


def season_leaders(season, current, position=None, sort="points", limit=10, max_price=None):
    """Top players of a finished season from the FPL archive. sort: points, goals, assists, clean_sheets, bonus, value."""
    if season is None or season >= current:
        return {"error": "Pick a finished season (e.g. 2024/25); for this season use the live projections."}
    if season < FIRST_ARCHIVE:
        return {"error": f"The archive starts at {season_label(FIRST_ARCHIVE)}."}
    rows = _vaastav(season)
    if not rows:
        return {"error": f"Couldn't load the {season_label(season)} archive."}
    out = []
    for r in rows:
        pos = POS.get(int(_f(r.get("element_type"))))
        if position and pos != position:
            continue
        end = _f(r.get("now_cost")) / 10
        start = end - _f(r.get("cost_change_start")) / 10
        if max_price is not None and start > max_price:
            continue
        pts = int(_f(r.get("total_points")))
        out.append({"name": r.get("web_name"), "team": r.get("_team"), "pos": pos, "points": pts,
                    "minutes": int(_f(r.get("minutes"))), "goals": int(_f(r.get("goals_scored"))),
                    "assists": int(_f(r.get("assists"))), "clean_sheets": int(_f(r.get("clean_sheets"))),
                    "bonus": int(_f(r.get("bonus"))), "price_start": round(start, 1), "price_end": round(end, 1),
                    "value": round(pts / start, 1) if start else 0})
    key = {"points": "points", "goals": "goals", "assists": "assists", "clean_sheets": "clean_sheets",
           "bonus": "bonus", "value": "value"}.get(sort, "points")
    out.sort(key=lambda r: -r[key])
    return {"season": season_label(season), "position": position or "all", "sorted_by": key, "players": out[:limit]}


def my_history(entry_id):
    h = data.entry_history(entry_id)
    info = data.entry(entry_id)
    cur = h.get("current", [])
    chips = {c["event"]: CHIP_NAME.get(c["name"], c["name"]) for c in h.get("chips", [])}
    gws = [{"gw": g["event"], "points": g["points"], "hits": g["event_transfers_cost"], "transfers": g["event_transfers"],
            "bench": g["points_on_bench"], "overall_rank": g["overall_rank"], "chip": chips.get(g["event"])} for g in cur]
    best = max(gws, key=lambda g: g["points"] - g["hits"], default=None)
    worst = min(gws, key=lambda g: g["points"] - g["hits"], default=None)
    return {
        "team": info.get("name"), "started": info.get("started_event"),
        "past_seasons": [{"season": p["season_name"], "points": p["total_points"], "rank": p["rank"]} for p in h.get("past", [])],
        "this_season": {"points": info.get("summary_overall_points"), "overall_rank": info.get("summary_overall_rank"),
                        "hits_taken": sum(g["hits"] for g in gws), "bench_points": sum(g["bench"] for g in gws),
                        "best_gw": best, "worst_gw": worst, "chips_used": [{"gw": k, "chip": v} for k, v in sorted(chips.items())],
                        "gameweeks": gws},
    }


def archive_player(season, text, current):
    """A player named in `text`, looked up in a finished season's archive (for players no longer in the game)."""
    import re
    import unicodedata
    norm = lambda x: "".join(c for c in unicodedata.normalize("NFKD", (x or "").lower()) if not unicodedata.combining(c))
    words = " " + re.sub(r"[^a-z0-9' -]", " ", norm(text)) + " "
    r = season_leaders(season, current, limit=2000)
    best = None
    for p in r.get("players", []):
        nm = norm(p["name"])
        for cand in {nm, nm.split(".")[-1]}:
            if len(cand) >= 3 and f" {cand} " in words and (best is None or p["minutes"] > best["minutes"]):
                best = p
    return {**best, "season": r["season"]} if best else None
