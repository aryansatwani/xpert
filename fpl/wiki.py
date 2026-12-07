"""Wikipedia, read through its public API: which clubs play in a season, who manages them, and each manager's career.

Manager pages carry a "Managerial statistics" table with exact From/To dates and match records for every club.
"""
import hashlib
import os
import re
import threading
import time
from datetime import datetime, timezone
from urllib.parse import quote

from . import data
from .names import norm

API = ("https://en.wikipedia.org/w/api.php?action=query&format=json&formatversion=2&prop=revisions&rvslots=main"
       "&rvprop=content&redirects=1&titles=")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December")
# Wikimedia's API policy asks automated clients to name themselves, not pose as a browser
HEADERS = {"User-Agent": "XPERT-fantasy-tool/1.0 (personal non-commercial fantasy football helper; python-requests)"}
LINK = re.compile(r"\[\[([^|\]#]+)(?:#[^|\]]*)?(?:\|([^\]]+))?\]\]")
DATE = re.compile(rf"(?:(\d{{1,2}}) )?({'|'.join(MONTHS)}) (\d{{4}})|\b([Pp]resent)\b")
RECORD = re.compile(r"\{\{\s*(?:WDL|Win draw lose)\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)", re.I)


_queue = threading.Lock()
_last = [0.0]
GAP = 1.5  # seconds between requests to Wikipedia (only when a page isn't cached)


def fetch(url, key, ttl):
    """data._get for Wikipedia: cached copies are returned at once; downloads queue one at a time, GAP seconds apart,
    so several parts of XPERT starting together never trip Wikipedia's rate limit."""
    path = os.path.join(data.CACHE_DIR, key + ".json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < ttl:
        return data._get(url, key, ttl, headers=HEADERS)
    with _queue:
        time.sleep(max(0.0, _last[0] + GAP - time.time()))
        try:
            return data._get(url, key, ttl, headers=HEADERS)
        finally:
            _last[0] = time.time()


def pages(titles, ttl=12 * data.HOUR):
    """{requested title: (final title after redirects, wikitext or None)}, 20 pages per request."""
    out, titles = {}, sorted(set(titles))
    for i in range(0, len(titles), 20):
        chunk = titles[i:i + 20]
        key = hashlib.sha256("|".join(chunk).encode()).hexdigest()[:16]
        j = fetch(API + quote("|".join(chunk)), f"wiki/{key}", ttl)["query"]
        text = {p["title"]: p["revisions"][0]["slots"]["main"]["content"] for p in j["pages"] if p.get("revisions")}
        moved = {x["from"]: x["to"] for k in ("normalized", "redirects") for x in j.get(k, [])}
        for t in chunk:
            end = t
            while end in moved:
                end = moved[end]
            out[t] = (end, text.get(end))
    return out


def _clean(s):
    """Drop references, footnotes and comments (they hold links and dates of their own)."""
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<ref[^>/]*/>", "", s)
    s = re.sub(r"<ref[^>]*>.*?</ref>", "", s, flags=re.S)
    return re.sub(r"\{\{\s*(?:efn|refn|sfn)[^{}]*(?:\{\{[^{}]*\}\}[^{}]*)*\}\}", "", s, flags=re.S | re.I)


def links(text):
    return [(m.group(1).strip(), (m.group(2) or m.group(1)).strip()) for m in LINK.finditer(text or "")]


def club_managers(titles):
    """{club page title: [(manager page title, shown name), ...]} from each club's infobox (joint managers: several)."""
    out = {}
    for t, (_, text) in pages(titles).items():
        m = re.search(r"^\s*\|\s*(?:manager|head ?coach|coach)\s*=(.*)$", _clean(text or ""), re.M | re.I)
        out[t] = links(m.group(1)) if m else []
    return out


def _when(m, now):
    if m.group(4):
        return now
    return datetime(int(m.group(3)), MONTHS.index(m.group(2)) + 1, int(m.group(1) or 1), tzinfo=timezone.utc)


def parse_career(text, now):
    """[{"team", "title", "start", "end", "active", "record"}] from a manager's statistics table."""
    text = _clean(text or "")
    out = []
    for table in re.findall(r"\{\|.*?^\|\}", text, re.S | re.M):
        if not RECORD.search(table) or "From" not in table:
            continue
        club = None
        for row in re.split(r"^\|-.*$", table, flags=re.M):
            if re.search(r"!.*\bTotal\b|\bTotal\b.*totals", row, re.I | re.S) and not LINK.search(row):
                continue
            dates = list(DATE.finditer(row))
            if not dates:
                continue
            before = row[:dates[0].start()]
            # the club cell: a link, plain text (a second spell is often not linked), or absent (rowspan: same club as above)
            plain = re.sub(r'\{\{.*?\}\}|[\w-]+\s*=("[^"]*"|[\w:;-]+)|[\W_]+(?=[\W_])', " ", before, flags=re.S).strip(" |!'\n")
            club = links(before)[-1] if links(before) else (plain, plain) if len(plain) > 2 else club
            if not club or dates[0].group(4):
                continue
            rec = RECORD.search(row)
            active = len(dates) == 1 or bool(dates[1].group(4))
            out.append({"title": club[0], "team": club[1], "start": _when(dates[0], now),
                        "end": now if active else _when(dates[1], now), "active": active,
                        "record": dict(zip(("matches", "wins", "draws", "losses"), (int(x.replace(",", "")) for x in rec.groups())))
                        if rec else {}})
        if out:
            break
    return out


def managers(clubs, now):
    """clubs: {team id: club page title}. {team id: {"name", "stints"}}; a manager whose page has no table gets no stints."""
    who = club_managers(clubs.values())
    people = {p[0] for ps in who.values() for p in ps}
    career = {t: parse_career(text, now) for t, (_, text) in pages(people).items()} if people else {}
    return {tid: {"name": " & ".join(p[1] for p in who[title]), "stints": career.get(who[title][0][0], [])}
            for tid, title in clubs.items() if who.get(title)}


def _plain(name):
    return re.sub(r"\b(f c|a f c|fc|afc)\b", "", norm(name).replace("&", "and")).strip()


def season_clubs(page, names):
    """Club page titles from a season page. names: {team id: [known names]}; a club's link or its label must match exactly,
    and the page must be a football club's ("Leeds" and "Paris" are also linked as cities)."""
    _, text = pages([page])[page]
    found = {}
    for title, label in links(_clean(text or "")):
        for n in (title, label):
            if title not in found.setdefault(_plain(n), []):
                found[_plain(n)].append(title)
    cands = {tid: list(dict.fromkeys(t for n in ns for t in found.get(_plain(n), []))) for tid, ns in names.items()}
    is_club = {t: bool(re.search(r"\{\{\s*infobox football club\s*(\||$)", body or "", re.I | re.M))
               for t, (_, body) in pages([t for ts in cands.values() for t in ts]).items()}
    return {tid: next(t for t in ts if is_club[t]) for tid, ts in cands.items() if any(is_club[t] for t in ts)}
