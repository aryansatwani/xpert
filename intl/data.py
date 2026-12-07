"""International football data.

* Results: martj42/international_results on GitHub (every men's international since 1872, updated regularly) - the
  same dataset the SJC Consultancy notebooks used, plus penalty shootouts.
* Fixtures, groups and live results of current competitions: ESPN's soccer feed.
* Squads and player form: FotMob - each national team's latest squad (with club and market value) and every
  player's recent matches (club and country) with match ratings and minutes.
Everything is cached on disk under the FPL cache folder (cache/intl/...).
"""
import difflib
import io
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from fpl import data as fdata

GH = "https://raw.githubusercontent.com/martj42/international_results/master/"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/soccer"
ESPN_V2 = "https://site.api.espn.com/apis/v2/sports/soccer"
FOTMOB = "https://www.fotmob.com/api/data"
HOUR = fdata.HOUR

# competitions we follow: ESPN slug -> (label, kind)
#   kind "tournament": groups + knockouts (simulated to the title); "groups": a league/qualifying phase (table odds)
COMPETITIONS = {
    "afc.asian.cup": ("AFC Asian Cup 2027", "tournament"),
    "caf.nations_qual": ("AFCON 2027 qualifiers", "groups"),
    "uefa.nations": ("UEFA Nations League", "groups"),
    "concacaf.nations.league": ("CONCACAF Nations League", "groups"),
    "afc.saff.championship": ("SAFF Championship", "groups"),
    "caf.nations": ("Africa Cup of Nations", "tournament"),
    "uefa.euro": ("UEFA Euro", "tournament"),
    "uefa.euroq": ("Euro qualifiers", "groups"),
    "conmebol.america": ("Copa América", "tournament"),
    "concacaf.gold": ("CONCACAF Gold Cup", "tournament"),
    "fifa.world": ("FIFA World Cup", "tournament"),
    "fifa.worldq.uefa": ("World Cup qualifiers · UEFA", "groups"),
    "fifa.worldq.afc": ("World Cup qualifiers · AFC", "groups"),
    "fifa.worldq.caf": ("World Cup qualifiers · CAF", "groups"),
    "fifa.worldq.conmebol": ("World Cup qualifiers · CONMEBOL", "groups"),
    "fifa.worldq.concacaf": ("World Cup qualifiers · CONCACAF", "groups"),
}

# ESPN / FotMob names -> the results dataset's names
ALIASES = {
    "Kyrgyz Republic": "Kyrgyzstan", "Congo DR": "DR Congo", "Türkiye": "Turkey", "Turkiye": "Turkey",
    "Czechia": "Czech Republic", "China": "China PR", "USA": "United States", "United States of America": "United States",
    "Korea Republic": "South Korea", "Korea DPR": "North Korea", "Côte d'Ivoire": "Ivory Coast", "Cote d'Ivoire": "Ivory Coast",
    "Cape Verde Islands": "Cape Verde", "Cabo Verde": "Cape Verde", "IR Iran": "Iran", "Bosnia-Herzegovina": "Bosnia and Herzegovina",
    "Republic of Ireland": "Republic of Ireland", "Ireland": "Republic of Ireland", "Chinese Taipei": "Taiwan",
    "Curacao": "Curaçao", "St. Kitts and Nevis": "Saint Kitts and Nevis", "St. Lucia": "Saint Lucia",
    "St. Vincent and the Grenadines": "Saint Vincent and the Grenadines", "The Gambia": "Gambia", "Gambia The": "Gambia",
    "Brunei Darussalam": "Brunei", "Macao": "Macau", "Swaziland": "Eswatini", "Timor-Leste": "East Timor",
    "Sao Tome and Principe": "São Tomé and Príncipe", "Congo": "Congo", "Hong Kong, China": "Hong Kong",
    "North Macedonia": "North Macedonia", "Guinea Bissau": "Guinea-Bissau",
}


def _norm(s):
    return "".join(c for c in unicodedata.normalize("NFKD", (s or "").lower()) if not unicodedata.combining(c)).strip()


# ------------------------------------------------------------------ results
def results():
    """All international results (+ neutral flag, tournament). Cached for 12 hours."""
    txt = fdata._get_text(GH + "results.csv", "intl/results", 12 * HOUR)
    df = pd.read_csv(io.StringIO(txt), parse_dates=["date"])
    return df.dropna(subset=["home_score", "away_score"]).astype({"home_score": int, "away_score": int})


def _scores():
    """{(home, away, date): (home score, away score)} for the last 120 days."""
    r = results()
    r = r[r.date >= pd.Timestamp.now() - pd.Timedelta(days=120)]
    return {(x.home_team, x.away_team, x.date): (x.home_score, x.away_score) for x in r.itertuples()}


def shootouts():
    txt = fdata._get_text(GH + "shootouts.csv", "intl/shootouts", 24 * HOUR)
    return pd.read_csv(io.StringIO(txt), parse_dates=["date"])


_names = {"t": 0, "set": set()}


def canon(name):
    """Any source's country name -> the results dataset's name."""
    if not name:
        return name
    name = ALIASES.get(name, name)
    if time.time() - _names["t"] > 6 * HOUR:
        r = results()
        _names["set"] = set(r.home_team) | set(r.away_team)
        _names["norm"] = {_norm(n): n for n in _names["set"]}
        _names["t"] = time.time()
    if name in _names["set"]:
        return name
    hit = _names["norm"].get(_norm(name))
    if hit:
        return hit
    m = difflib.get_close_matches(name, list(_names["set"]), n=1, cutoff=0.88)
    return m[0] if m else name


# ------------------------------------------------------------------ ESPN competitions
def _espn(url, key, ttl):
    return fdata._get(url, key, ttl)


LOGO_FROM = {"caf.nations_qual": "caf.nations", "uefa.euroq": "uefa.euro", "fifa.worldq.uefa": "fifa.world",
             "fifa.worldq.afc": "fifa.world", "fifa.worldq.caf": "fifa.world", "fifa.worldq.conmebol": "fifa.world",
             "fifa.worldq.concacaf": "fifa.world", "afc.saff.championship": None}


def league_logo(slug):
    """Competition logo from ESPN (qualifiers borrow their tournament's logo)."""
    slug = LOGO_FROM.get(slug, slug)
    if not slug:
        return None
    try:
        j = _espn(f"{ESPN}/{slug}/scoreboard", f"intl/espn_logo_{slug}", 7 * 24 * HOUR)
        logos = ((j.get("leagues") or [{}])[0].get("logos") or [])
        href = logos[0].get("href") if logos else None
        return None if not href or "default-team-logo" in href else href
    except Exception:
        return None


def fixtures(slug, months=None):
    """Every match of a competition in the current window (played and to play), with ESPN group notes."""
    from datetime import date
    if months is None:
        t = date.today()
        months = []
        y, m = t.year, t.month - 2
        for _ in range(12):
            if m <= 0:
                y, m = y - 1, m + 12
            if m > 12:
                y, m = y + 1, m - 12
            months.append(f"{y}{m:02d}")
            m += 1
    ev = {}
    for ym in months:
        try:
            j = _espn(f"{ESPN}/{slug}/scoreboard?dates={ym}", f"intl/espn_{slug}_{ym}", 3 * HOUR)
        except Exception:
            continue
        for e in j.get("events", []):
            ev[e["id"]] = e
    out = []
    final = _scores() if any((e.get("date") or "")[:10] <= date.today().isoformat() and not e["status"]["type"].get("completed")
                             for e in ev.values()) else {}
    for e in sorted(ev.values(), key=lambda e: e.get("date", "")):
        c = e["competitions"][0]
        cs = c.get("competitors", [])
        if len(cs) != 2:
            continue
        home = next((x for x in cs if x.get("homeAway") == "home"), cs[0])
        away = next((x for x in cs if x is not home), cs[1])
        st = e["status"]["type"]
        # only completed matches count (ESPN marks postponed/cancelled games as "post" too)
        played = bool(st.get("completed")) and st.get("state") == "post"
        out.append({
            "id": e["id"], "date": e.get("date"), "state": "post" if played else ("in" if st.get("state") == "in" else "pre"),
            "status": st.get("detail"), "postponed": "postpon" in (st.get("detail") or "").lower(),
            "home": canon(home["team"]["displayName"]), "away": canon(away["team"]["displayName"]),
            "home_display": home["team"]["displayName"], "away_display": away["team"]["displayName"],
            "home_logo": home["team"].get("logo"), "away_logo": away["team"].get("logo"),
            "hs": int(home["score"]) if played and str(home.get("score", "")).isdigit() else None,
            "as": int(away["score"]) if played and str(away.get("score", "")).isdigit() else None,
            "neutral": bool(c.get("neutralSite")), "venue": (c.get("venue") or {}).get("fullName"),
            "note": " ".join(n.get("headline", "") for n in c.get("notes", []) or []),
            "round": (e.get("season") or {}).get("slug") or "",
        })
        f = out[-1]
        if f["state"] != "post" and final:  # our copy of ESPN is older than the match: take the score from the results dataset
            day = pd.Timestamp(f["date"][:10])
            hit = next((final[k] for d in (0, -1, 1) if (k := (f["home"], f["away"], day + pd.Timedelta(days=d))) in final), None)
            if hit:
                f.update(state="post", status="FT", hs=hit[0], **{"as": hit[1]})
    return out


def groups_season(slug, year):
    """{group name: [teams]} for a past edition (ESPN standings by season)."""
    try:
        j = _espn(f"{ESPN_V2}/{slug}/standings?season={year}", f"intl/espn_std_{slug}_{year}", 30 * 24 * HOUR)
    except Exception:
        return {}
    return {(ch.get("name") or "Group"): [canon(e["team"]["displayName"]) for e in (ch.get("standings") or {}).get("entries", [])]
            for ch in j.get("children", []) or []}


# places ESPN still lists as "TBD" but that are already decided (checked on Wikipedia)
GROUP_FIX = {"afc.asian.cup": {"Group E": {"TBD": "Yemen"}}}


def groups(slug):
    """{group name: [teams]} from ESPN standings (current season), plus the standings rows."""
    try:
        j = _espn(f"{ESPN_V2}/{slug}/standings", f"intl/espn_std_{slug}", 6 * HOUR)
    except Exception:
        return {}, {}
    gs, rows = {}, {}
    for ch in j.get("children", []) or []:
        name = ch.get("name") or ch.get("abbreviation") or "Group"
        entries = (ch.get("standings") or {}).get("entries", [])
        fix = GROUP_FIX.get(slug, {}).get(name, {})
        gs[name] = [fix.get(canon(e["team"]["displayName"]), canon(e["team"]["displayName"])) for e in entries]
        for e in entries:
            st = {s.get("name"): s.get("value") for s in e.get("stats", [])}
            rows[canon(e["team"]["displayName"])] = st
    return gs, rows


# ------------------------------------------------------------------ FotMob squads + player form
FOTMOB_NAME = {"United Arab Emirates": "UAE", "Republic of Ireland": "Ireland", "United States": "USA",
               "South Korea": "South Korea", "North Korea": "North Korea", "China PR": "China", "DR Congo": "DR Congo",
               "Bosnia and Herzegovina": "Bosnia and Herzegovina", "Ivory Coast": "Ivory Coast", "Curaçao": "Curacao"}


def fotmob_team_id(country):
    """National team id on FotMob (senior men's side), via its search."""
    country = FOTMOB_NAME.get(country, country)
    key = f"intl/fm_search_{_norm(country).replace(' ', '_')}"
    try:
        j = fdata._get(f"{FOTMOB}/search/suggest?term={country}&lang=en", key, 30 * 24 * HOUR)
    except Exception:
        return None
    if not isinstance(j, list):
        return None
    for block in j or []:
        for s in block.get("suggestions", []):
            if s.get("type") == "team" and (s.get("leagueId") in (0, None)) and _norm(s.get("name")) in (_norm(country), _norm(ALIASES.get(country, country))):
                return int(s["id"])
    for block in j or []:
        for s in block.get("suggestions", []):
            n = s.get("name") or ""
            if s.get("type") == "team" and s.get("leagueId") in (0, None) and "(W)" not in n and not any(
                    x in n for x in ("U17", "U19", "U20", "U21", "U23")):
                return int(s["id"])
    return None


_REV = {}


def squad(country):
    """Latest FotMob squad of a nation: [{id, name, club, value, age, position}] (cached a day)."""
    tid = fotmob_team_id(country) or fotmob_team_id(next((k for k, v in ALIASES.items() if v == country and k != country), country))
    if not tid:
        return None
    try:
        t = fdata._get(f"{FOTMOB}/teams?id={tid}", f"intl/fm_team_{tid}", 24 * HOUR)
    except Exception:
        return None
    if not isinstance(t, dict):
        return None
    sq = (t.get("squad") or {}).get("squad") or []
    out = []
    for grp in sq:
        if grp.get("title") == "coach":
            continue
        for m in grp.get("members", []):
            out.append({"id": m["id"], "name": m.get("name"), "club": m.get("cname"), "value": m.get("transferValue") or 0,
                        "age": m.get("age"), "position": m.get("positionIdsDesc") or grp.get("title")})
    return {"team_id": tid, "players": out}


def player_matches(pid):
    """A player's recent matches (club + country) with rating and minutes (cached 3 days)."""
    try:
        p = fdata._get(f"{FOTMOB}/playerData?id={pid}", f"intl/fm_player_{pid}", 72 * HOUR)
    except Exception:
        return []
    out = []
    if not isinstance(p, dict):
        return out
    for m in p.get("recentMatches") or []:
        r = (m.get("ratingProps") or {}).get("rating")
        try:
            r = float(r)
        except (TypeError, ValueError):
            r = None
        out.append({"date": (m.get("matchDate") or {}).get("utcTime", "")[:10], "minutes": m.get("minutesPlayed") or 0,
                    "rating": r, "league": m.get("leagueName"), "team": m.get("teamName"),
                    "goals": m.get("goals") or 0, "assists": m.get("assists") or 0})
    return out


def squads(countries, with_players=True, workers=6):
    """{country: {"players": [... + recent matches], ...}} for many nations at once."""
    with ThreadPoolExecutor(workers) as ex:
        sq = dict(zip(countries, ex.map(squad, countries)))
    if with_players:
        pids = sorted({p["id"] for s in sq.values() if s for p in s["players"]})
        with ThreadPoolExecutor(workers) as ex:
            pm = dict(zip(pids, ex.map(player_matches, pids)))
        for s in sq.values():
            if s:
                for p in s["players"]:
                    p["matches"] = pm.get(p["id"], [])
    return sq
