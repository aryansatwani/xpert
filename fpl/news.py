"""Injury & suspension tracker.

Sources, most to least authoritative:
  * FPL news / status / chance of playing (official, from the Premier League)
  * FotMob injury list (expected return date)
  * Yellow-card counts vs Premier League suspension thresholds
  * Articles from BBC Sport and Sky Sports RSS feeds that mention the player alongside injury / team-news words
Reddit (r/FantasyPL) blocks unauthenticated access, so it isn't used.
"""
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from . import data
from .names import norm

FEEDS = {
    "BBC Sport": "https://feeds.bbci.co.uk/sport/football/premier-league/rss.xml",
    "Sky Sports": "https://www.skysports.com/rss/11661",
}
KEYWORDS = ("injur", "fitness", "ruled out", "doubt", "hamstring", "knee", "ankle", "groin", "calf", "muscle",
            "suspend", "ban", "red card", "return", "setback", "surgery", "team news", "out for", "sidelined",
            "illness", "concussion", "scan", "fracture", "strain")
STADIUMS = ("old trafford", "villa park", "goodison park", "selhurst park", "craven cottage", "turf moor",
             "st james park", "stamford bridge", "anfield road", "elland road", "carrow road", "bramall lane",
             "portman road", "molineux", "london stadium", "city ground", "vitality stadium", "falmer")
# Premier League yellow-card bans: 5 in the first 19 league games (1 match), 10 before game 32 (2), 15 (3)
YELLOW_RULES = [(5, 19, 1), (10, 32, 2), (15, 38, 3)]


def _feed(name, url):
    try:
        txt = data._get_text(url, f"news/{re.sub('[^a-z]', '', name.lower())}", 3600)
        root = ET.fromstring(txt.encode("utf-8"))
    except Exception:
        return []
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        desc = re.sub("<[^>]+>", "", it.findtext("description") or "").strip()
        try:
            when = parsedate_to_datetime(it.findtext("pubDate"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
        except Exception:
            when = None
        items.append({"source": name, "title": title, "desc": desc, "link": it.findtext("link"), "when": when})
    return items


def build(boot, model_players=None):
    now = datetime.now(timezone.utc)
    by_id = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t for t in boot["teams"]}
    cur_gw = next((e["id"] for e in boot["events"] if e["is_current"]), 1)
    extra = {p["id"]: p for p in (model_players or [])}

    articles = []
    for name, url in FEEDS.items():
        articles += _feed(name, url)
    articles = [a for a in articles if a["when"] is None or (now - a["when"]).days <= 10]

    # match articles to players by surname / web name (+ team name to avoid false hits on common names)
    name_hits = {}
    for e in boot["elements"]:
        key = norm(e["web_name"]).split(".")[-1].strip()
        if len(key) >= 4:
            name_hits.setdefault(key, []).append(e["id"])
    linked = {}
    for a in articles:
        text = norm(a["title"] + " " + a["desc"])
        for venue in STADIUMS:  # e.g. "Old Trafford" must not tag the player Trafford
            text = text.replace(venue, " ")
        if not any(k in text for k in KEYWORDS):
            continue
        for key, ids in name_hits.items():
            if re.search(rf"\b{re.escape(key)}\b", text):
                cands = ids if len(ids) == 1 else [i for i in ids if norm(teams[by_id[i]["team"]]["name"]) in text]
                for i in cands:
                    linked.setdefault(i, []).append({"source": a["source"], "title": a["title"], "link": a["link"],
                                                     "when": a["when"].strftime("%d %b %H:%M") if a["when"] else None})

    injuries = []
    for e in boot["elements"]:
        flagged = e["status"] != "a" or (e["chance_of_playing_next_round"] is not None and e["chance_of_playing_next_round"] < 100)
        mp = extra.get(e["id"], {})
        fm_ret = ((mp.get("workload") or {}).get("injury_text"))
        if not flagged and not fm_ret and e["id"] not in linked:
            continue
        if not flagged and not linked.get(e["id"]) and e["minutes"] < 90:
            continue
        added = e.get("news_added")
        injuries.append({
            "id": e["id"], "name": e["web_name"], "team": teams[e["team"]]["short_name"], "pos": e["element_type"],
            "price": e["now_cost"] / 10, "own": float(e["selected_by_percent"]),
            "status": {"a": "Available", "d": "Doubtful", "i": "Injured", "s": "Suspended", "u": "Unavailable", "n": "Not in squad"}.get(e["status"], e["status"]),
            "chance_next": e["chance_of_playing_next_round"], "chance_this": e["chance_of_playing_this_round"],
            "news": e["news"], "news_added": added[:16].replace("T", " ") if added else None,
            "fotmob_return": fm_ret, "articles": linked.get(e["id"], [])[:4],
            "exp_mins": mp.get("exp_mins"), "xp_next": mp.get("xp_next"),
        })
    injuries.sort(key=lambda x: (x["chance_next"] if x["chance_next"] is not None else 100, -x["own"]))

    suspensions = []
    for e in boot["elements"]:
        y = e["yellow_cards"]
        for limit, by_game, games in YELLOW_RULES:
            if cur_gw <= by_game and y >= limit - 1:
                suspensions.append({"id": e["id"], "name": e["web_name"], "team": teams[e["team"]]["short_name"],
                                    "pos": e["element_type"], "yellows": y, "limit": limit, "deadline_gw": by_game,
                                    "ban_games": games, "own": float(e["selected_by_percent"]),
                                    "state": "Suspended / banned next" if y >= limit else "One booking from a ban"})
                break
    suspensions.sort(key=lambda x: (-x["yellows"], -x["own"]))
    return {"injuries": injuries, "suspensions": suspensions,
            "articles": [{**a, "when": a["when"].strftime("%d %b %H:%M") if a["when"] else None} for a in articles
                         if any(k in norm(a["title"] + " " + a["desc"]) for k in KEYWORDS)][:40],
            "sources": {k: sum(1 for a in articles if a["source"] == k) for k in FEEDS}, "fetched": time.time()}
