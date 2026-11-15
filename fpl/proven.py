"""Proven managers: people in the current top 10k who have also done it before.

From the Top 10k sample (the whole top 1k plus every 10th page of the top 10k), keep managers with at least
MIN_GOOD_SEASONS finishes inside GOOD_RANK in their last LOOKBACK seasons. A good current rank alone can be one
lucky chip; a repeat record is skill. Then summarise what this group does now: transfers, captaincy, ownership,
hits, and when they've played each chip this window.

Past-season ranks are cached for a week (they can't change); this season's chips and picks refresh as usual.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from . import data
from .elite import SAMPLE_PAGES, TOP1K_PAGES, _picks, _standings, summarise

GOOD_RANK = 100_000
MIN_GOOD_SEASONS = 2
LOOKBACK = 5
CHIP_NAME = {"wildcard": "Wildcard", "freehit": "Free Hit", "bboost": "Bench Boost", "3xc": "Triple Captain"}


def _history(eid, ttl):
    try:
        return data._get(f"{data.FPL}/entry/{eid}/history/", f"proven/{eid}", ttl)
    except Exception:
        return None


def _is_proven(hist):
    past = (hist or {}).get("past", [])[-LOOKBACK:]
    good = [p for p in past if p.get("rank") and p["rank"] <= GOOD_RANK]
    return len(good) >= MIN_GOOD_SEASONS, good, past


def build(boot):
    by_id = {e["id"]: e for e in boot["elements"]}
    gw = next((e["id"] for e in boot["events"] if e["is_current"]), None)
    if not gw:
        return {"error": "No gameweek has started yet."}
    pages = tuple(sorted(set(TOP1K_PAGES) | set(SAMPLE_PAGES)))
    with ThreadPoolExecutor(6) as ex:
        rows = [r for page in ex.map(_standings, pages) for r in page]
    rank_now = {r["entry"]: r["rank"] for r in rows}
    entries = list(dict.fromkeys(r["entry"] for r in rows))

    # past ranks never change mid-season: a week's cache is plenty for the screening pass
    with ThreadPoolExecutor(6) as ex:
        hists = dict(zip(entries, ex.map(lambda e: _history(e, 7 * 24 * data.HOUR), entries)))
    proven, records = [], {}
    for eid, h in hists.items():
        ok, good, past = _is_proven(h)
        if ok:
            proven.append(eid)
            records[eid] = {"good": len(good), "seasons": len(past), "best": min(p["rank"] for p in good)}
    if not proven:
        return {"error": "No proven managers found in the sample.", "screened": len(entries)}

    with ThreadPoolExecutor(8) as ex:
        now = dict(zip(proven, ex.map(lambda e: _picks(e, gw), proven)))
        prev = dict(zip(proven, ex.map(lambda e: _picks(e, gw - 1), proven))) if gw > 1 else {}
    summary = summarise(proven, now, prev, by_id)

    # chips this window (each chip has its own window): refresh more often than the past-season screen (12h)
    wins = {}
    for c in boot["chips"]:
        if c["start_event"] <= gw <= c["stop_event"]:
            wins[c["name"]] = (c["start_event"], c["stop_event"])
    with ThreadPoolExecutor(6) as ex:
        fresh = dict(zip(proven, ex.map(lambda e: _history(e, 12 * data.HOUR), proven)))
    chip_rows = []
    n = len(proven)
    for name in ("wildcard", "freehit", "bboost", "3xc"):
        if name not in wins:
            continue
        lo, hi = wins[name]
        played = Counter()
        for eid in proven:
            for c in (fresh.get(eid) or {}).get("chips", []):
                if c["name"] == name and lo <= c["event"] <= hi:
                    played[c["event"]] += 1
        k = sum(played.values())
        gws = sorted(played.elements())
        chip_rows.append({"chip": name, "label": CHIP_NAME.get(name, name), "window": [lo, hi], "played": k,
                          "played_pct": round(100 * k / n, 1), "holding_pct": round(100 * (n - k) / n, 1),
                          "median_gw": gws[len(gws) // 2] if gws else None,
                          "by_gw": [{"gw": g, "count": c, "pct": round(100 * c / n, 1)} for g, c in sorted(played.items())]})
    win = {"start": min(w[0] for w in wins.values()), "stop": max(w[1] for w in wins.values())} if wins else None

    ranks = sorted(rank_now[e] for e in proven if e in rank_now)
    return {
        "gw": gw, "managers": len(proven), "screened": len(entries),
        "rule": f"{MIN_GOOD_SEASONS}+ top-{GOOD_RANK // 1000}k finishes in their last {LOOKBACK} seasons",
        "median_rank_now": ranks[len(ranks) // 2] if ranks else None,
        "summary": summary, "chips": chip_rows,
        "window": win,
    }
