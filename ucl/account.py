"""Signed-in UEFA access (your own session, captured once by connect_uefa.py on your PC).

Used for what UEFA keeps behind its login: your team, your mini-leagues and rivals' teams, and the world
leaderboard (top 1k). Requests replay the session cookies with a Chrome network fingerprint.
"""
import hashlib
import json
import os
import time

from curl_cffi import requests as cr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = "https://gaming.uefa.com/en/uclfantasy/services/api"


def _path(email):
    d = os.path.join(os.environ.get("DATA_DIR", ROOT), "uefa")
    return os.path.join(d, hashlib.sha256(email.strip().lower().encode()).hexdigest()[:16] + ".json")


def load(email):
    try:
        with open(_path(email), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


class Session:
    def __init__(self, sess):
        self.guid = sess["guid"]
        self.s = cr.Session(impersonate="chrome")
        for c in sess["cookies"]:
            if c.get("name") and c.get("value") is not None:
                self.s.cookies.set(c["name"], c["value"], domain=c.get("domain") or "gaming.uefa.com", path=c.get("path") or "/")
        self.headers = {"Accept": "application/json", "Referer": "https://gaming.uefa.com/en/uclfantasy/",
                        **(sess.get("headers") or {})}

    def get(self, path, **params):
        params.setdefault("buster", str(int(time.time() * 1000)))
        r = self.s.get(f"{API}/{path}", params=params, headers=self.headers, timeout=40)
        if r.status_code != 200:
            raise RuntimeError(f"UEFA returned HTTP {r.status_code}")
        j = r.json()
        meta = j.get("meta") or {}
        if meta.get("success") is False:
            raise PermissionError(meta.get("message") or "UEFA refused the request (session expired?)")
        return (j.get("data") or {}).get("value")

    # ---- the calls the official site makes
    def my_team(self, md, phase=1):
        return self.get(f"Gameplay/user/{self.guid}/team", matchdayId=md, phaseId=phase)

    def private_leagues(self):
        return self.get(f"Leagues/user/{self.guid}/private", pageNo=1, topNo=1000)

    def public_leagues(self):
        return self.get(f"Leagues/user/{self.guid}/public", favTeamId=0, lang="en")

    def league_table(self, league_id, page=1, chunk=50):
        return self.get(f"Leagues/{league_id}/leagueleaderboard", optType=1, phaseId=0, matchdayId=0,
                        vPageChunk=chunk, vPageNo=page, vPageOneChunk=chunk, leagueID=league_id)

    def opponent_team(self, opp_guid, md=0, phase=0):
        return self.get(f"Gameplay/user/{self.guid}/opponent-team", matchdayId=md, phaseId=phase, opponentguid=opp_guid)
