"""SQLite store for the cricket section: historical matches and over-by-over states (from Cricsheet), live
snapshots and the predictions made on them (from ESPN), team ratings, and results.

One file: DATA_DIR/cricket/cricket.db. WAL mode so the live poller can write while pages read.
"""
import json
import os
import sqlite3
import threading

ROOT = os.path.join(os.environ.get("DATA_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "cricket")
PATH = os.path.join(ROOT, "cricket.db")
_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    id TEXT PRIMARY KEY,            -- 'cs:<cricsheet id>' or 'espn:<event id>'
    source TEXT, fmt TEXT,          -- fmt: ODI | T20 | Test
    gender TEXT, team_type TEXT,    -- international | club
    competition TEXT, start_date TEXT, venue TEXT, city TEXT,
    team1 TEXT, team2 TEXT,         -- team1 batted first
    toss_winner TEXT, toss_decision TEXT,
    winner TEXT, result TEXT,       -- result: win | tie | draw | no result
    max_overs INTEGER, method TEXT, -- method: e.g. D/L when rain-adjusted
    first_total INTEGER
);
CREATE TABLE IF NOT EXISTS states (   -- one row per completed over (training data)
    match_id TEXT, innings INTEGER, over INTEGER,
    batting TEXT, bowling TEXT,
    runs INTEGER, wickets INTEGER, balls INTEGER,
    runs_last30 INTEGER, wkts_last30 INTEGER,
    target INTEGER,                 -- limited overs, 2nd innings
    lead INTEGER,                   -- Tests: batting side's runs minus opponent's, all innings so far
    match_balls INTEGER,            -- Tests: balls bowled in the match so far
    innings_total INTEGER,          -- final total of this innings (label for projected score)
    PRIMARY KEY (match_id, innings, over)
);
CREATE INDEX IF NOT EXISTS states_match ON states(match_id);
CREATE TABLE IF NOT EXISTS live (     -- every poll of a live match
    event_id TEXT, ts REAL, fmt TEXT, innings INTEGER, overs REAL, runs INTEGER, wickets INTEGER,
    target INTEGER, state TEXT, payload TEXT, prediction TEXT,
    PRIMARY KEY (event_id, ts)
);
CREATE TABLE IF NOT EXISTS live_matches (
    event_id TEXT PRIMARY KEY, league_id TEXT, fmt TEXT, name TEXT, competition TEXT,
    team1 TEXT, team2 TEXT, venue TEXT, start TEXT, status TEXT, winner TEXT, result TEXT,
    updated REAL, settled INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ratings (
    team TEXT, fmt TEXT, rating REAL, matches INTEGER, updated TEXT,
    PRIMARY KEY (team, fmt)
);
CREATE TABLE IF NOT EXISTS lineups (     -- who played, and what they did (player form)
    match_id TEXT, team TEXT, player_id TEXT, name TEXT,
    bat_runs INTEGER, bat_balls INTEGER, bat_out INTEGER,
    bowl_balls INTEGER, bowl_runs INTEGER, bowl_wkts INTEGER,
    PRIMARY KEY (match_id, player_id)
);
CREATE INDEX IF NOT EXISTS lineups_player ON lineups(player_id);
CREATE TABLE IF NOT EXISTS people (id TEXT PRIMARY KEY, name TEXT, cricinfo TEXT);
CREATE TABLE IF NOT EXISTS player_ratings (   -- current form per format (1.0 = format average)
    player_id TEXT, fmt TEXT, name TEXT, team TEXT, bat REAL, bowl REAL,
    bat_balls REAL, bowl_balls REAL, last_date TEXT,
    PRIMARY KEY (player_id, fmt)
);
CREATE INDEX IF NOT EXISTS people_cricinfo ON people(cricinfo);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def conn():
    c = getattr(_local, "c", None)
    if c is None:
        os.makedirs(ROOT, exist_ok=True)
        c = sqlite3.connect(PATH, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.executescript(SCHEMA)
        _local.c = c
    return c


def get_meta(k, default=None):
    r = conn().execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return json.loads(r["v"]) if r else default


def set_meta(k, v):
    c = conn()
    c.execute("INSERT OR REPLACE INTO meta(k, v) VALUES (?, ?)", (k, json.dumps(v)))
    c.commit()
