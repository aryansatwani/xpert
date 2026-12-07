"""Premier League clubs' fixtures in Europe and the domestic cups, from sources that allow automated use.

* Champions, Europa and Conference League: UEFA's match feed (exact kick-off times).
* FA Cup and EFL Cup: the season pages on Wikipedia, read through its public API. Ties appear there soon after each draw.
  Before the FA Cup third-round draw every PL club is listed with "opponent TBC" on the round's date (flagged tentative:
  shown to users, not used for rotation, because the exact day isn't known).
* ESPN fills in for any competition whose main source fails.
"""
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from . import data, espn
from . import wiki
from .names import TEAM_ALIASES, match_team, norm

UEFA = "https://match.uefa.com/v5/matches"
UEFA_COMPS = {1: "UCL", 14: "UEL", 2019: "UECL"}
WIKI = "https://en.wikipedia.org/w/api.php?action=parse&format=json&formatversion=2&prop=wikitext&redirects=1&page="
WIKI_COMPS = ("FA Cup", "EFL Cup")
OFF = {"CANCELED", "CANCELLED", "ABANDONED", "POSTPONED"}
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December")
DATE = re.compile(rf"(\d{{1,2}}) ({'|'.join(MONTHS)}) (\d{{4}})")
PAGE = 100


# ------------------------------------------------------------------ Europe (UEFA)
def _uefa(comp_id, label, teams, start, end):
    """[(fpl team id, fixture)] for one UEFA competition, month by month."""
    out, season = [], (end.year + 1 if end.month >= 7 else end.year)
    for ym in espn._months(start, end):
        first = datetime(int(ym[:4]), int(ym[4:]), 1)
        last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        offset = 0
        while True:
            rows = data._get(f"{UEFA}?competitionId={comp_id}&seasonYear={season}&fromDate={first:%Y-%m-%d}&toDate={last:%Y-%m-%d}"
                             f"&limit={PAGE}&offset={offset}&order=ASC", f"cups/uefa_{comp_id}_{ym}_{offset}", 6 * data.HOUR)
            for m in rows:
                if m.get("status") in OFF or not (m.get("kickOffTime") or {}).get("dateTime"):
                    continue
                when = datetime.fromisoformat(m["kickOffTime"]["dateTime"].replace("Z", "+00:00"))
                h, a = m["homeTeam"], m["awayTeam"]
                for me, opp, home in ((h, a, True), (a, h, False)):
                    if me.get("countryCode") != "ENG":
                        continue
                    tid = match_team({"name": me["internationalName"], "short_name": me.get("teamCode") or "-"}, teams)
                    if tid:
                        out.append((tid, {"date": when, "comp": label, "opp": opp.get("internationalName") or "TBC", "home": home}))
            if len(rows) < PAGE:
                break
            offset += PAGE
    return out


# ------------------------------------------------------------------ domestic cups (Wikipedia)
def _boxes(text):
    """The body of every {{Football box ...}} template (braces can be nested inside)."""
    for m in re.finditer(r"\{\{\s*football box", text, re.I):
        depth, i = 0, m.start()
        while i < len(text):
            if text.startswith("{{", i):
                depth += 1; i += 2
            elif text.startswith("}}", i):
                depth -= 1; i += 2
                if not depth:
                    break
            else:
                i += 1
        yield text[m.start():i]


def _param(box, name):
    m = re.search(rf"^\s*\|\s*{name}\s*=(.*)$", box, re.M)
    return m.group(1).strip() if m else ""


def _date(text):
    m = DATE.search(text or "")
    return datetime(int(m.group(3)), MONTHS.index(m.group(2)) + 1, int(m.group(1)), tzinfo=timezone.utc) if m else None


def _club(text):
    """'[[AFC Bournemouth|Bournemouth]] (1)' -> ('AFC Bournemouth', 'Bournemouth')"""
    m = re.search(r"\[\[([^|\]]+)(?:\|([^\]]+))?\]\]", text)
    if not m:
        plain = re.sub(r"\(\d+\)|['{}]", "", text).strip()
        return plain, plain
    return m.group(1).strip(), (m.group(2) or m.group(1)).strip()


def _key(name):
    return re.sub(r"\b(f c|a f c|fc|afc)\b", "", norm(name).replace("&", "and")).strip()


def parse_cup(text, label, team_keys):
    """[(fpl team id, fixture)] from a cup's season page. team_keys: {normalised club name: fpl team id}; exact matches
    only, because hundreds of lower-league clubs have similar names."""
    out, sections = [], re.split(r"^==\s*([^=]+?)\s*==\s*$", text, flags=re.M)
    round_date = {m.group(1).strip().lower(): _date(m.group(2)) for m in
                  re.finditer(r"^\|\s*\[\[[^|\]]+\|([^\]]+)\]\]\s*\|\|([^|\n]+)\|\|", text, re.M)}
    for title, body in zip(sections[1::2], sections[2::2]):
        seen = set()
        for box in _boxes(body):
            when = _date(_param(box, "date"))
            tbc = when is None
            when = when or round_date.get(title.lower())
            if not when:
                continue
            raw = _param(box, "time")
            t = re.search(r"(\d{1,2})[:.](\d{2})", raw)
            hh, mm = (int(t.group(1)), int(t.group(2))) if t else (15, 0)
            when += timedelta(hours=hh, minutes=mm) - timedelta(hours=1 if re.search(r"BST|British Summer", raw) else 0)
            clubs = [_club(_param(box, "team1")), _club(_param(box, "team2"))]
            for k, (full, short) in enumerate(clubs):
                tid = team_keys.get(_key(full)) or team_keys.get(_key(short))
                if tid:
                    seen.add(tid)
                    out.append((tid, {"date": when, "comp": label, "opp": clubs[1 - k][1] or "TBC", "home": k == 0,
                                      "tentative": tbc}))
        if label == "FA Cup" and title.lower() == "third round" and not seen:  # not drawn yet: every PL club enters here
            when = round_date.get("third round")
            if when:
                out += [(tid, {"date": when + timedelta(hours=15), "comp": label, "opp": "TBC", "home": None,
                               "tentative": True}) for tid in set(team_keys.values())]
    return out


def _wiki(label, team_keys, season):
    page = f"{season}–{(season + 1) % 100:02d} {label}"
    j = wiki.fetch(WIKI + quote(page), f"cups/wiki_{norm(label).replace(' ', '_')}_{season}", 6 * data.HOUR)
    if "parse" not in j:
        raise ValueError(f"Wikipedia has no page called {page}")
    rows = parse_cup(j["parse"]["wikitext"], label, team_keys)
    if not rows:
        raise ValueError(f"no Premier League ties found on {page}")
    return rows


# ------------------------------------------------------------------ all together
def schedule(boot, start, end):
    """({fpl_team_id: [{"date", "comp", "opp", "home", "tentative"}]}, {competition: source used or None}) in [start, end]."""
    names = {t["id"]: [t["name"], *TEAM_ALIASES.get(t["name"], [])] for t in boot["teams"]}
    keys = {_key(n): tid for tid, ns in names.items() for n in ns}
    season = datetime.fromisoformat(boot["events"][0]["deadline_time"].replace("Z", "+00:00")).year
    out, sources, fallback = {tid: [] for tid in names}, {}, None
    jobs = [(label, "UEFA", lambda c=c, l=label: _uefa(c, l, names, start, end)) for c, label in UEFA_COMPS.items()] + \
           [(label, "Wikipedia", lambda l=label: _wiki(l, keys, season)) for label in WIKI_COMPS]
    for label, source, load in jobs:
        try:
            rows = load()
            sources[label] = source
        except Exception as e:
            print(f"[cups] {label} from {source} failed: {e!r}; trying ESPN", flush=True)
            if fallback is None:
                fallback = espn.schedule(boot, start, end)
            rows = [(tid, f) for tid, fl in fallback[0].items() for f in fl if f["comp"] == label]
            sources[label] = "ESPN" if rows else None
        for tid, f in rows:
            if start <= f["date"] <= end:
                out[tid].append({"tentative": False, **f})
    for fl in out.values():
        fl.sort(key=lambda f: f["date"])
    return out, sources
