"""What the best managers are doing: a sample of the overall top 10k (plus the top 100 in full) and any
expert team IDs you add. Shows ownership, captaincy, effective ownership, chips, transfers, hits and the
template team, from their picks at the latest deadline (FPL only reveals picks once a deadline passes)."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

from . import data

OVERALL = 314
TOP100_PAGES = (1, 2)
TOP1K_PAGES = tuple(range(1, 21))          # the whole top 1,000
SAMPLE_PAGES = tuple(range(1, 201, 10))   # every 10th page of the top 10k -> ~1,000 managers spread evenly through it


def _standings(page):
    try:
        return data.league_standings(OVERALL, page)["standings"]["results"]
    except Exception:
        return []


def _picks(eid, gw):
    try:
        return data.entry_picks(eid, gw)
    except Exception:
        return None


def summarise(entries, picks_now, picks_prev, by_id):
    n = 0
    own, xi, cap, vice, eo = Counter(), Counter(), Counter(), Counter(), Counter()
    chips, t_in, t_out = Counter(), Counter(), Counter()
    hits, transfers_made, pts, value, bank = [], [], [], [], []
    for eid in entries:
        p = picks_now.get(eid)
        if not p:
            continue
        n += 1
        eh = p["entry_history"]
        pts.append(eh["points"]); value.append(eh["value"] / 10); bank.append(eh["bank"] / 10)
        chip = p.get("active_chip")
        if chip:
            chips[chip] += 1
        for pk in p["picks"]:
            own[pk["element"]] += 1
            if pk["multiplier"] > 0:
                xi[pk["element"]] += 1
            eo[pk["element"]] += pk["multiplier"]
            if pk["is_captain"]:
                cap[pk["element"]] += 1
            if pk["is_vice_captain"]:
                vice[pk["element"]] += 1
        prev = picks_prev.get(eid)
        if prev and chip not in ("wildcard", "freehit") and prev.get("active_chip") != "freehit":
            a = {pk["element"] for pk in p["picks"]}
            b = {pk["element"] for pk in prev["picks"]}
            for i in a - b:
                t_in[i] += 1
            for o in b - a:
                t_out[o] += 1
            transfers_made.append(len(a - b))
            hits.append(eh.get("event_transfers_cost", 0))
    if not n:
        return None

    def rows(counter, k=15):
        return [{"id": i, "name": by_id[i]["web_name"] if i in by_id else str(i), "count": c, "pct": round(100 * c / n, 1)}
                for i, c in counter.most_common(k)]

    # template squad: most-owned 2 GK / 5 DEF / 5 MID / 3 FWD, XI by formation rules on ownership
    pos_of = lambda i: by_id[i]["element_type"] if i in by_id else 0
    squad = []
    for et, k in ((1, 2), (2, 5), (3, 5), (4, 3)):
        squad += [i for i, _ in own.most_common() if pos_of(i) == et][:k]
    ranked = sorted(squad, key=lambda i: -xi[i])
    gk = [i for i in ranked if pos_of(i) == 1][:1]
    need = [i for i in ranked if pos_of(i) == 2][:3] + [i for i in ranked if pos_of(i) == 3][:2] + [i for i in ranked if pos_of(i) == 4][:1]
    rest = [i for i in ranked if pos_of(i) != 1 and i not in need]
    caps = {2: 5, 3: 5, 4: 3}
    xi_t = gk + need
    for i in rest:
        if len(xi_t) >= 11:
            break
        if sum(1 for j in xi_t if pos_of(j) == pos_of(i)) < caps[pos_of(i)]:
            xi_t.append(i)
    moved = sum(transfers_made) or 0
    return {
        "managers": n,
        "avg_points": round(sum(pts) / n, 1), "avg_value": round(sum(value) / n, 1), "avg_bank": round(sum(bank) / n, 1),
        "ownership": rows(own, 40), "captaincy": rows(cap, 10), "vice": rows(vice, 5),
        "eo": [{"id": i, "name": by_id[i]["web_name"] if i in by_id else str(i), "eo": round(100 * c / n, 1)} for i, c in eo.most_common(40)],
        "eo_map": {i: round(100 * c / n, 1) for i, c in eo.items()},
        "own_map": {i: round(100 * c / n, 1) for i, c in own.items()},
        "chips": {k: round(100 * v / n, 1) for k, v in chips.items()},
        "transfers_in": rows(t_in, 15), "transfers_out": rows(t_out, 15),
        "in_map": {i: round(100 * c / n, 1) for i, c in t_in.items()},
        "out_map": {i: round(100 * c / n, 1) for i, c in t_out.items()},
        "avg_transfers": round(moved / len(transfers_made), 2) if transfers_made else None,
        "hit_takers_pct": round(100 * sum(1 for h in hits if h > 0) / len(hits), 1) if hits else None,
        "rolled_pct": round(100 * sum(1 for t in transfers_made if t == 0) / len(transfers_made), 1) if transfers_made else None,
        "template_squad": squad, "template_xi": xi_t,
    }


def build(boot, experts=()):
    by_id = {e["id"]: e for e in boot["elements"]}
    gw = next((e["id"] for e in boot["events"] if e["is_current"]), None)
    if not gw:
        return {"error": "No gameweek has started yet."}
    all_pages = tuple(sorted(set(TOP1K_PAGES) | set(SAMPLE_PAGES)))
    with ThreadPoolExecutor(6) as ex:
        pages = dict(zip(all_pages, ex.map(_standings, all_pages)))
    entries = lambda ps: [r["entry"] for p in ps for r in pages.get(p, [])]
    top100, top1k, sample = entries(TOP100_PAGES), entries(TOP1K_PAGES), entries(SAMPLE_PAGES)
    expert_ids = [int(x["id"]) for x in experts if str(x.get("id", "")).isdigit()]
    everyone = list(dict.fromkeys(top1k + sample + expert_ids))
    with ThreadPoolExecutor(8) as ex:
        now = dict(zip(everyone, ex.map(lambda e: _picks(e, gw), everyone)))
        prev = dict(zip(everyone, ex.map(lambda e: _picks(e, gw - 1), everyone))) if gw > 1 else {}

    exp_rows = []
    for x in experts:
        try:
            eid = int(x["id"])
        except (KeyError, ValueError, TypeError):
            continue
        p = now.get(eid)
        if not p:
            exp_rows.append({"name": x.get("name") or str(eid), "id": eid, "error": "not found"})
            continue
        pv = prev.get(eid)
        a = {pk["element"] for pk in p["picks"]}
        b = {pk["element"] for pk in pv["picks"]} if pv else a
        cap = next((pk["element"] for pk in p["picks"] if pk["is_captain"]), None)
        try:
            info = data.entry(eid)
        except Exception:
            info = {}
        exp_rows.append({
            "name": x.get("name") or info.get("name") or str(eid), "id": eid, "team_name": info.get("name"),
            "overall_rank": info.get("summary_overall_rank"), "gw_points": p["entry_history"]["points"],
            "chip": p.get("active_chip"), "captain": by_id[cap]["web_name"] if cap in by_id else None,
            "in": [by_id[i]["web_name"] for i in a - b if i in by_id], "out": [by_id[i]["web_name"] for i in b - a if i in by_id],
            "hit": p["entry_history"].get("event_transfers_cost", 0),
            "squad": [pk["element"] for pk in p["picks"]],
        })

    ev = next(e for e in boot["events"] if e["id"] == gw)
    overall = {
        "average": ev.get("average_entry_score"), "highest": ev.get("highest_score"),
        "chip_plays": {c["chip_name"]: c["num_played"] for c in ev.get("chip_plays", [])},
        "most_captained": by_id.get(ev.get("most_captained"), {}).get("web_name"),
        "most_transferred_in": by_id.get(ev.get("most_transferred_in"), {}).get("web_name"),
        "transfers_made": ev.get("transfers_made"),
    }
    return {
        "gw": gw, "top100": summarise(top100, now, prev, by_id), "top1k": summarise(top1k, now, prev, by_id),
        "top10k": summarise(sample, now, prev, by_id),
        "experts": exp_rows, "overall": overall,
        "sample_note": f"Top 100 and top 1k in full ({len(top1k)} managers); top 10k from every 10th page ({len(sample)} managers). Picks at the GW{gw} deadline.",
    }
