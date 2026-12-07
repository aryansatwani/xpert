"""Fetching + disk caching for the free data sources (official FPL API, Understat)."""
import json
import os
import time
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor

import requests

FPL = "https://fantasy.premierleague.com/api"
UNDERSTAT = "https://understat.com/getLeagueData/EPL/{season}"
CACHE_DIR = os.path.join(os.environ.get("DATA_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "cache")

_session = requests.Session()
_session.headers["User-Agent"] = "Mozilla/5.0 (fpl-recommender personal use)"

MIN = 60
HOUR = 3600
FETCH_DEADLINE = 60  # seconds a single download may take in total, however slowly the server trickles data
HOST_COOLDOWN = 10 * MIN  # after a site fails every retry, skip it (use cached copies) for this long
REFUSED_COOLDOWN = 3 * HOUR  # after a site refuses us (401/403), leave it alone for longer
MAINTENANCE_HOSTS = {"understat.com"}  # answers "We will come back soon" with status 200 when it is down
OPTIONAL_HOSTS = {"www.fotmob.com", "site.api.espn.com"}  # the models work without these

_host_down_until = {}


class HostDown(Exception):
    pass


def _host(url):
    return url.split("/")[2]


def _unreachable(e):
    return isinstance(e, (requests.ConnectionError, requests.Timeout, TimeoutError, HostDown))


def _fetch(url, timeout=25, headers=None, deadline=FETCH_DEADLINE):
    """GET with a hard wall-clock limit. requests' `timeout` only bounds each pause between bytes,
    so a server that keeps sending a byte now and then could otherwise hold a worker forever."""
    if time.time() < _host_down_until.get(_host(url), 0):
        raise HostDown(f"{_host(url)} unreachable recently; using cached data")
    start = time.monotonic()
    with _session.get(url, timeout=(10, timeout), headers=headers, stream=True) as r:
        if r.status_code == 429 and _host(url) == "en.wikipedia.org":  # asked to slow down: do so, and use cached pages
            wait = r.headers.get("Retry-After", "")
            _host_down_until[_host(url)] = time.time() + max(int(wait) if wait.isdigit() else 0, 2 * MIN)
            raise HostDown("Wikipedia asked us to slow down")
        if r.status_code in (401, 403) and _host(url) in OPTIONAL_HOSTS:
            _host_down_until[_host(url)] = time.time() + REFUSED_COOLDOWN
            print(f"[fetch] {_host(url)} refused the request ({r.status_code}); leaving it alone for "
                  f"{REFUSED_COOLDOWN // HOUR} h", flush=True)
            raise HostDown(f"{_host(url)} is refusing XPERT's requests ({r.status_code})")
        r.raise_for_status()
        chunks = []
        for chunk in r.iter_content(64 * 1024):
            chunks.append(chunk)
            if time.monotonic() - start > deadline:
                raise TimeoutError(f"download took over {deadline}s: {url}")
        r._content = b"".join(chunks)
        return r


def _get(url, key, ttl, headers=None):
    path = os.path.join(CACHE_DIR, key + ".json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    last_err = None
    for attempt in range(3):
        try:
            r = _fetch(url, timeout=25, headers=headers)
            data = r.json()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            return data
        except Exception as e:  # network hiccup / rate limit: back off, then fall back to stale cache
            last_err = e
            if isinstance(e, HostDown):
                break
            if isinstance(e, ValueError) and _host(url) in MAINTENANCE_HOSTS:  # a web page instead of data
                _host_down_until[_host(url)] = time.time() + HOUR
                print(f"[fetch] {_host(url)} is down for maintenance; using cached data for an hour", flush=True)
                break
            time.sleep(1.5 * (attempt + 1))
    else:
        if _unreachable(last_err):  # every retry failed to reach the site: stop trying it for a while
            _host_down_until[_host(url)] = time.time() + HOST_COOLDOWN
            print(f"[fetch] {_host(url)} unreachable ({type(last_err).__name__}); skipping it for "
                  f"{HOST_COOLDOWN // MIN} min", flush=True)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    raise last_err


def _get_text(url, key, ttl):
    """Like _get, for text files (CSV)."""
    path = os.path.join(CACHE_DIR, key + ".txt")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl:
        with open(path, encoding="utf-8") as f:
            return f.read()
    try:
        r = _fetch(url, timeout=40)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(r.text)
        return r.text
    except Exception:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return f.read()
        raise


def _current_season():
    now = time.gmtime()
    return now.tm_year if now.tm_mon >= 7 else now.tm_year - 1


def _is_historical(root, fn):
    """Files that never change: finished-match lineups, the FPL archive, and past-season Understat data."""
    base = os.path.basename(root)
    if base == "vaastav" or (base == "understat" and fn.startswith("match_")):
        return True
    if base == "jolpica":  # F1 results of past seasons
        years = [int(t) for t in fn.replace(".", "_").split("_") if t.isdigit() and len(t) == 4]
        return bool(years) and max(years) < datetime.now(timezone.utc).year
    if base == "f1":  # track outlines and fantasy points of past race weekends (all but the newest)
        if fn == "tracks.json":
            return True
        if fn.startswith("players_"):
            gds = [int(f[8:-5]) for f in os.listdir(root) if f.startswith("players_") and f[8:-5].isdigit()]
            return fn[8:-5].isdigit() and gds and int(fn[8:-5]) < max(gds) - 1
    digits = [int(t) for t in fn.replace(".", "_").split("_") if t.isdigit() and len(t) == 4]
    understat_file = base == "understat" or fn.startswith("understat_")
    return bool(digits) and understat_file and max(digits) < _current_season()


def clear_cache(keep_elements=True):
    """Refresh: mark everything that can change as out of date, so it is downloaded again. The old copies stay as a
    fallback in case a source is down. Historical data never changes, so it is left alone."""
    for root, _, files in os.walk(CACHE_DIR):
        if keep_elements and os.path.basename(root) == "element":
            continue
        for fn in files:
            if _is_historical(root, fn):
                continue
            os.utime(os.path.join(root, fn), (0, 0))


def freshness():
    """When each source was last downloaded (epoch seconds), for the 'last refreshed' display."""
    def mtime(key):
        p = os.path.join(CACHE_DIR, key)
        return (os.path.getmtime(p) or None) if os.path.exists(p) else None  # 0 = marked out of date

    def oldest(sub, prefix=""):
        d = os.path.join(CACHE_DIR, sub)
        if not os.path.isdir(d):
            return None
        ts = [os.path.getmtime(os.path.join(d, f)) for f in os.listdir(d) if f.startswith(prefix)]
        return (min(ts) or None) if ts else None

    season = _current_season()
    return {
        "FPL prices & news": mtime("bootstrap.json"),
        "Fixtures": mtime("fixtures.json"),
        "Player histories": oldest("element"),
        "Understat xG": mtime(f"understat_{season}.json"),
        "FotMob match logs": oldest("fotmob", "player_"),
        "Cup & Europe fixtures": oldest("cups"),
    }


def bootstrap():
    return _get(f"{FPL}/bootstrap-static/", "bootstrap", 30 * MIN)


def fixtures():
    return _get(f"{FPL}/fixtures/", "fixtures", 30 * MIN)


def element_summary(pid):
    return _get(f"{FPL}/element-summary/{pid}/", f"element/{pid}", 12 * HOUR)


def element_summaries(ids, workers=8):
    with ThreadPoolExecutor(workers) as ex:
        return dict(zip(ids, ex.map(element_summary, ids)))


def entry(eid):
    return _get(f"{FPL}/entry/{eid}/", f"entry/{eid}", 10 * MIN)


def entry_history(eid):
    return _get(f"{FPL}/entry/{eid}/history/", f"entry/{eid}_history", 10 * MIN)


def entry_transfers(eid):
    return _get(f"{FPL}/entry/{eid}/transfers/", f"entry/{eid}_transfers", 10 * MIN)


def entry_picks(eid, gw):
    # picks are fixed once a deadline passes (only auto-subs change), so a long cache is safe
    return _get(f"{FPL}/entry/{eid}/event/{gw}/picks/", f"entry/{eid}_picks_{gw}", 6 * HOUR)


def league_standings(lid, page=1):
    return _get(f"{FPL}/leagues-classic/{lid}/standings/?page_standings={page}",
                f"league/{lid}_{page}", 10 * MIN)


def understat_league(season):
    """season = starting year, e.g. 2026 for 2026/27. Returns {} if Understat is unreachable."""
    try:
        return _get(UNDERSTAT.format(season=season), f"understat_{season}", 6 * HOUR,
                    headers={"X-Requested-With": "XMLHttpRequest"})
    except Exception:
        return {}
