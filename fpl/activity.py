"""Who is using XPERT: sign-ins, visits and the teams each account looks at (shown to the admin on the Users tab).

One file, DATA_DIR/activity.json:
  users  {email: {"last_seen", "visits", "signins", "teams": {fpl team id: {"first", "last"}}}}
  log    the latest LOG_MAX events, oldest first: {"ts", "email", "event", "detail"}
Nothing else is recorded: no IP addresses, no passwords.
"""
import json
import os
import threading
import time

from . import auth

PATH = os.path.join(auth.DATA_DIR, "activity.json")
LOG_MAX = 1000
VISIT_GAP = 30 * 60   # a request after this long without one counts as a new visit
SAVE_EVERY = 60       # "last seen" reaches the disk at most this often

_lock = threading.Lock()
_state = None
_saved = 0.0


def _load():
    global _state
    if _state is None:
        try:
            with open(PATH, encoding="utf-8") as f:
                _state = json.load(f)
        except FileNotFoundError:
            _state = {"since": time.time(), "users": {}, "log": []}
        except ValueError:  # keep a damaged file for inspection instead of overwriting it
            os.replace(PATH, PATH + ".bad")
            _state = {"since": time.time(), "users": {}, "log": []}
    return _state


def _save():
    global _saved
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_state, f)
    os.replace(tmp, PATH)
    _saved = time.time()


def _user(email):
    return _load()["users"].setdefault(email, {"last_seen": 0, "visits": 0, "signins": 0, "teams": {}})


def _add(email, event, detail=""):
    log = _state["log"]
    log.append({"ts": time.time(), "email": email, "event": event, "detail": detail})
    del log[:-LOG_MAX]


def _safely(fn):
    """Logging must never break a page."""
    def run(*a):
        try:
            with _lock:
                fn(*a)
        except Exception as e:
            print("[activity] not saved:", repr(e), flush=True)
    return run


@_safely
def seen(email):
    """Called on every signed-in request."""
    u, now = _user(email), time.time()
    new = now - u["last_seen"] > VISIT_GAP
    u["last_seen"] = now
    if new:
        u["visits"] += 1
        _add(email, "visit")
    if new or now - _saved > SAVE_EVERY:
        _save()


@_safely
def signed_in(email, event):
    """event: "signed in", "created account" or "reset password"."""
    u = _user(email)
    u["signins"] += 1
    _add(email, event)
    _save()


@_safely
def team(email, entry_id, name):
    """An FPL team was analysed; logged once per visit-length gap so re-running the optimiser doesn't flood the log."""
    u, now = _user(email), time.time()
    t = u["teams"].setdefault(str(entry_id), {"first": now, "last": 0})
    if now - t["last"] > VISIT_GAP:
        _add(email, "opened FPL team", f"{name} ({entry_id})")
    t["last"] = now
    _save()


def snapshot():
    with _lock:
        return json.loads(json.dumps(_load()))
