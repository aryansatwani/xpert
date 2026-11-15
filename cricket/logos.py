"""Team logos for the cricket section: every logo ESPN shows is remembered (franchise crests, national badges);
national teams without one fall back to their flag."""
import time

from . import db

_mem = {"t": 0, "map": {}}


def remember(name, url):
    if not name or not url:
        return
    m = db.get_meta("logos", {}) if time.time() - _mem["t"] > 60 else _mem["map"]
    if m.get(name) != url:
        m[name] = url
        db.set_meta("logos", m)
    _mem.update({"map": m, "t": time.time()})


def get(name):
    if time.time() - _mem["t"] > 300:
        _mem.update({"map": db.get_meta("logos", {}) or {}, "t": time.time()})
    m = _mem["map"]
    if name in m:
        return m[name]
    try:
        from intl import geo
        return geo.flag(name)
    except Exception:
        return None


def table(names):
    return {n: get(n) for n in names if n}
