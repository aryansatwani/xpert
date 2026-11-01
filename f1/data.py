"""F1 data: the official F1 Fantasy feeds (prices, points, schedule, rules) and Jolpica (the Ergast successor)
for historical race, qualifying and sprint results by season and by circuit."""
import json
import os
import threading
import time
from datetime import datetime, timezone

import requests
from curl_cffi import requests as cr

from fpl import data as fdata

FANTASY = "https://fantasy.formula1.com/feeds"
JOLPICA = "https://api.jolpi.ca/ergast/f1"
MIN, HOUR, YEAR = 60, 3600, 365 * 24 * 3600
_last_jolpica = [0.0]


def _cache(key):
    return os.path.join(fdata.CACHE_DIR, "f1", key + ".json")


def _read(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _fresh(p, ttl):
    """Cached copy if it's young enough and intact (a damaged file is treated as missing)."""
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < ttl:
        try:
            return _read(p)
        except (ValueError, OSError):
            os.remove(p)
    return None


def _write(p, d):
    # write to a temp file and swap it in, so two threads never leave a half-written cache file
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, p)


def fantasy(path, key, ttl):
    p = _cache(key)
    hit = _fresh(p, ttl)
    if hit is not None:
        return hit
    try:
        r = cr.get(f"{FANTASY}/{path}", impersonate="chrome", timeout=40)
        r.raise_for_status()
        d = r.json()["Data"]["Value"]
        _write(p, d)
        return d
    except Exception:
        if os.path.exists(p):
            return _read(p)
        raise


def constraints():
    return fantasy("limits/constraints.json", "constraints", 30 * MIN)


def schedule():
    return fantasy("schedule/raceday_en.json", "schedule", 6 * HOUR)


def players(gameday):
    cur = constraints().get("GamedayId") or 0
    return fantasy(f"drivers/{gameday}_en.json", f"players_{gameday}", 30 * MIN if gameday >= cur else YEAR)


def _jolpica(path, key, ttl):
    p = _cache("jolpica/" + key)
    hit = _fresh(p, ttl)
    if hit is not None:
        return hit
    for attempt in range(4):
        # Jolpica's fair-use limit is a few requests per second
        wait = 0.35 - (time.time() - _last_jolpica[0])
        if wait > 0:
            time.sleep(wait)
        _last_jolpica[0] = time.time()
        try:
            r = requests.get(f"{JOLPICA}/{path}", timeout=40, headers={"User-Agent": "xpert-fantasy (personal use)"})
            if r.status_code == 429:
                time.sleep(3 * (attempt + 1))
                continue
            r.raise_for_status()
            d = r.json()["MRData"]
            _write(p, d)
            return d
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    if os.path.exists(p):
        return _read(p)
    raise RuntimeError(f"Jolpica unavailable for {path}")


def _all_races(path, key, ttl, table="RaceTable"):
    """Page through a Jolpica result list (max 100 rows per page) and merge rows per race."""
    races, offset, total = {}, 0, None
    while total is None or offset < total:
        d = _jolpica(f"{path}?limit=100&offset={offset}", f"{key}_{offset}", ttl)
        total = int(d.get("total", 0))
        for r in d[table]["Races"]:
            k = (r["season"], r["round"])
            if k in races:
                for lst in ("Results", "QualifyingResults", "SprintResults"):
                    if lst in r:
                        races[k].setdefault(lst, []).extend(r[lst])
            else:
                races[k] = r
        offset += 100
        if not d[table]["Races"]:
            break
    return [races[k] for k in sorted(races, key=lambda k: (int(k[0]), int(k[1])))]


def season_schedule(year):
    return _jolpica(f"{year}.json?limit=100", f"schedule_{year}", 6 * HOUR)["RaceTable"]["Races"]


def results(year, kind="results"):
    """kind: results | qualifying | sprint.  Past seasons are cached for a year, the current one for 6 hours."""
    cur = datetime.now(timezone.utc).year
    return _all_races(f"{year}/{kind}.json", f"{kind}_{year}", 6 * HOUR if year >= cur else YEAR)


def circuit_results(circuit_id, since=2014):
    """Every race at a circuit since `since` (grid and finishing positions), for the track's overtaking profile."""
    rows = _all_races(f"circuits/{circuit_id}/results.json", f"circuit_{circuit_id}", 30 * 24 * HOUR)
    return [r for r in rows if int(r["season"]) >= since]
