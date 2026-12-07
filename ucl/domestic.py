"""Domestic league form of every UCL club, from the league tables on Wikipedia (used when FotMob is unavailable).

For each club: goals for and against per game in its own league this season, and the league's average. A season that is
only a few games old is topped up with last season's table (at half weight). ucl/model.py then scales these by the
league's strength (LEAGUE_FACTOR, roughly the UEFA country ranking), exactly as it does with FotMob's tables.
"""
import re

from fpl import wiki
from fpl.names import norm

from . import data

# UEFA country code -> the top division's name on Wikipedia, and whether its season runs within one calendar year
LEAGUES = {"ENG": ("Premier League", False), "ESP": ("La Liga", False), "ITA": ("Serie A", False),
           "GER": ("Bundesliga", False), "FRA": ("Ligue 1", False), "POR": ("Primeira Liga", False),
           "NED": ("Eredivisie", False), "BEL": ("Belgian Pro League", False), "TUR": ("Süper Lig", False),
           "AUT": ("Austrian Football Bundesliga", False), "CZE": ("Czech First League", False),
           "GRE": ("Super League Greece", False), "UKR": ("Ukrainian Premier League", False),
           "SVK": ("Slovak First Football League", False), "AZE": ("Azerbaijan Premier League", False),
           "SCO": ("Scottish Premiership", False), "SUI": ("Swiss Super League", False), "DEN": ("Danish Superliga", False),
           "CRO": ("Croatian Football League", False), "SRB": ("Serbian SuperLiga", False), "POL": ("Ekstraklasa", False),
           "CYP": ("Cypriot First Division", False), "ISR": ("Israeli Premier League", False),
           "NOR": ("Eliteserien", True), "SWE": ("Allsvenskan", True), "KAZ": ("Kazakhstan Premier League", True)}
TOP_UP_BELOW = 10  # games: below this, add last season's table at half weight
UEFA_MATCHES = "https://match.uefa.com/v5/matches"


def countries(season):
    """{UEFA team name: country code} for this season's Champions League (UEFA's match feed)."""
    out = {}
    for off in (0, 100, 200):
        rows = data.fdata._get(f"{UEFA_MATCHES}?competitionId=1&seasonYear={season + 1}&limit=100&offset={off}&order=ASC",
                               f"ucl/uefa_matches_{off}", 12 * data.HOUR)
        for m in rows:
            for side in ("homeTeam", "awayTeam"):
                t = m.get(side) or {}
                if t.get("countryCode") and not t.get("isPlaceHolder"):
                    out[t["internationalName"]] = t["countryCode"]
        if len(rows) < 100:
            break
    return out


def _params(body):
    """Template parameters, splitting on "|" only outside [[links]] and {{templates}}."""
    out, depth, cur, i = {}, 0, [], 0
    parts = []
    while i < len(body):
        two = body[i:i + 2]
        if two in ("[[", "{{"):
            depth += 1; cur.append(two); i += 2; continue
        if two in ("]]", "}}"):
            depth -= 1; cur.append(two); i += 2; continue
        if body[i] == "|" and depth == 0:
            parts.append("".join(cur)); cur = []
        else:
            cur.append(body[i])
        i += 1
    parts.append("".join(cur))
    for part in parts:
        k, eq, v = part.partition("=")
        if eq:
            out[k.strip()] = v.strip()
    return out


def _score(s):
    lk = wiki.links(s)
    s = lk[0][1] if lk else s  # a score can be a link, e.g. [[Arsenal F.C.–Chelsea F.C. rivalry|2–1]]
    m = re.match(r"\s*(\d+)\s*[–-]\s*(\d+)", s or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def _table_body(text):
    m = re.search(r"\{\{#invoke:\s*[Ss]ports table\s*\|\s*main(.*?)\n\}\}", wiki._clean(text or ""), re.S)
    return m.group(1) if m else None


def parse_table(text):
    """{club page title: (gf, ga, played)} from a season page's {{#invoke:Sports table|main ...}} (explicit columns, or
    worked out from its match grid when the table is generated automatically). Some leagues keep the table on a
    template page ({{2026–27 La Liga table}}); that page is fetched instead."""
    body = _table_body(text)
    if body is None:
        m = re.search(r"\{\{\s*(\d{4}(?:–\d{2})? [^{}|]+? table)\s*\}\}", text or "")
        if not m:
            return {}
        t = "Template:" + m.group(1)
        body = _table_body(wiki.pages([t])[t][1])
        if body is None:
            return {}
    p = _params(body)
    codes = {k[5:]: (wiki.links(v)[0][0] if wiki.links(v) else v) for k, v in p.items() if k.startswith("name_")}
    explicit = any(k.startswith("win_") for k in p)
    out = {}
    for c, title in codes.items():
        if explicit:
            n = sum(int(p.get(f"{k}_{c}") or 0) for k in ("win", "draw", "loss"))
            gf, ga = int(p.get(f"gf_{c}") or 0), int(p.get(f"ga_{c}") or 0)
        else:  # auto-generated standings: add up this club's results in the match grid
            gf = ga = n = 0
            for k, v in p.items():
                if not k.startswith("match_") or k[6:].count("_") != 1:
                    continue
                h, a = k[6:].split("_")
                sc = _score(v) if c in (h, a) else None
                if sc:
                    f, g = sc if c == h else sc[::-1]
                    gf, ga, n = gf + f, ga + g, n + 1
        if n:
            out[title] = (gf, ga, n)
    return out


def _page(cc, season, back=0):
    """Season page title. season = the UCL season's first year; calendar-year leagues use the season that ended before it."""
    name, calendar = LEAGUES[cc]
    y = season - back
    return f"{y} {name}" if calendar else f"{y}–{(y + 1) % 100:02d} {name}"


def club_form(clubs, cc_of, season):
    """clubs: {team id: club page title}; cc_of: {team id: country code}.
    {team id: (goals for/game, goals against/game, league goals/game, country code, games)}."""
    wanted = {cc for cc in cc_of.values() if cc in LEAGUES}
    titles = {(cc, back): _page(cc, season, back) for cc in wanted for back in (0, 1)}
    got = wiki.pages(titles.values())
    tables = {k: {norm(t): v for t, v in parse_table(got[p][1]).items()} for k, p in titles.items()}
    # Wikipedia redirects (e.g. "Bayern Munich" -> "FC Bayern Munich"): look clubs up by their final page title too
    redirects = wiki.pages(clubs.values())  # one batched lookup (cached), not one request per club
    final = {tid: norm(redirects[t][0]) for tid, t in clubs.items()}
    out = {}
    for tid, title in clubs.items():
        cc = cc_of.get(tid)
        if cc not in wanted:
            continue
        rows = []
        for back, weight in ((0, 1.0), (1, 0.5)):
            tb = tables[(cc, back)]
            me = tb.get(norm(title)) or tb.get(final[tid])
            if not me or not tb:
                continue
            games = sum(v[2] for v in tb.values())
            avg = sum(v[0] for v in tb.values()) / games * 2 if games else None  # both sides' goals per match
            rows.append((weight, me, avg))
            if back == 0 and me[2] >= TOP_UP_BELOW:
                break
        if not rows or not all(r[2] for r in rows):
            continue
        W = sum(w * me[2] for w, me, _ in rows)
        gf = sum(w * me[0] for w, me, _ in rows) / W
        ga = sum(w * me[1] for w, me, _ in rows) / W
        avg = sum(w * me[2] * a for w, me, a in rows) / W
        out[tid] = (gf, ga, avg, cc, int(round(sum(me[2] for _, me, _ in rows))))
    return out
