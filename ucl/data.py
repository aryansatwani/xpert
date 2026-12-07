"""UEFA Champions League Fantasy feeds (the same public JSON the official game site loads).

The site sits behind bot protection that rejects ordinary scripts, so requests impersonate a Chrome
browser's network fingerprint (curl_cffi). Responses are cached on disk like the FPL data.
"""
import json
import os
import time
from datetime import datetime, timezone

from curl_cffi import requests as cr

from fpl import data as fdata

COMP_ID = int(os.environ.get("UCL_COMP_ID", 90))  # 2026/27 season feed id
BASE = "https://gaming.uefa.com/en/uclfantasy/services/feeds"
MIN, HOUR = 60, 3600


def _get(path, key, ttl):
    p = os.path.join(fdata.CACHE_DIR, "ucl", key + ".json")
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < ttl:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    err = None
    for attempt in range(3):
        try:
            r = cr.get(f"{BASE}/{path}", impersonate="chrome", timeout=45)
            r.raise_for_status()
            d = r.json()["data"]["value"]
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(d, f)
            return d
        except Exception as e:
            err = e
            time.sleep(2 * (attempt + 1))
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    raise err


def constraints():
    return _get(f"constraints/constraints_{COMP_ID}.json", "constraints", 30 * MIN)


def fixtures():
    return _get(f"fixtures/fixtures_{COMP_ID}_en.json", "fixtures", 30 * MIN)


def teams():
    return _get(f"teams/teams_{COMP_ID}_en.json", "teams", 6 * HOUR)


def players(md):
    """Player list as of matchday `md` (stats are cumulative up to the previous matchday)."""
    cur = constraints().get("matchdayId")
    ttl = 30 * MIN if md >= (cur or 0) else 30 * 24 * HOUR  # past matchdays never change
    return _get(f"players/players_{COMP_ID}_en_{md}.json", f"players_{md}", ttl)["playerList"]


def final_points(md):
    """{player id: points} for a finished matchday. curGDPts is that matchday's score in its own feed; totPts is always
    today's season total whichever feed it is read from. Own cache key, so a copy saved mid-matchday is never used."""
    rows = _get(f"players/players_{COMP_ID}_en_{md}.json", f"players_final_{md}", 30 * 24 * HOUR)["playerList"]
    return {int(p["id"]): int(float(p.get("curGDPts") or 0)) for p in rows}


def parse_time(s):
    """UEFA feed dates: '10/13/26 06:45:00 PM' or '10/14/2026 21:00:00' (treated as UTC)."""
    for fmt in ("%m/%d/%y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%y %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue
    return None
