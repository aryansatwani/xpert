"""Past tournaments, replayed with the same method: for each tournament the results model is fitted only on
matches before its first game, then
  * every match of the tournament is predicted and checked against what happened,
  * the whole tournament is simulated from its real groups (pre-tournament title odds),
  * predicted group winners are compared with the actual ones.
Player form can't be rebuilt for old squads, so these replays use the results model alone (the SJC method).
"""
import json
import math
import os
import random
import time
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

from . import data, geo, model

SIMS = 4000
RHO = -0.05
PATH = os.path.join(os.environ.get("DATA_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "track", "intl", "history.json")

# each edition's colours (original palettes in the spirit of the tournament's look) and the competition's ESPN slug
THEMES = {
    "World Cup 2026": ("#111111", "#d4af37", "fifa.world"), "World Cup 2022": ("#8a1538", "#e9d8c4", "fifa.world"),
    "World Cup 2018": ("#0c1f4b", "#d4202c", "fifa.world"),
    "Euro 2024": ("#143b8c", "#ffcd00", "uefa.euro"), "Euro 2020": ("#0b2d72", "#e6007e", "uefa.euro"),
    "Copa América 2024": ("#0a2240", "#c8102e", "conmebol.america"), "Copa América 2021": ("#00703c", "#fedd00", "conmebol.america"),
    "Copa América 2019": ("#00843d", "#ffd100", "conmebol.america"),
    "AFCON 2025": ("#9e1b22", "#006233", "caf.nations"), "AFCON 2023": ("#e06c00", "#009e60", "caf.nations"),
    "AFCON 2021": ("#007a5e", "#ce1126", "caf.nations"), "AFCON 2019": ("#1a1a1a", "#c09300", "caf.nations"),
    "Asian Cup 2023": ("#8a1538", "#c5a572", "afc.asian.cup"), "Asian Cup 2019": ("#00732f", "#d71920", "afc.asian.cup"),
    "Gold Cup 2025": ("#0c2340", "#c9a227", "concacaf.gold"), "Gold Cup 2023": ("#0c2340", "#c9a227", "concacaf.gold"),
    "Gold Cup 2021": ("#0c2340", "#c9a227", "concacaf.gold"), "Gold Cup 2019": ("#0c2340", "#c9a227", "concacaf.gold"),
}

# (label, tournament name in the results data, first day, last day)
TOURNAMENTS = [
    ("World Cup 2026", "FIFA World Cup", "2026-06-01", "2026-07-31"),
    ("AFCON 2025", "African Cup of Nations", "2025-12-01", "2026-02-15"),
    ("Gold Cup 2025", "Gold Cup", "2025-06-01", "2025-07-31"),
    ("Euro 2024", "UEFA Euro", "2024-06-01", "2024-07-31"),
    ("Copa América 2024", "Copa América", "2024-06-01", "2024-07-31"),
    ("AFCON 2023", "African Cup of Nations", "2024-01-01", "2024-02-28"),
    ("Asian Cup 2023", "AFC Asian Cup", "2024-01-01", "2024-02-28"),
    ("Gold Cup 2023", "Gold Cup", "2023-06-01", "2023-07-31"),
    ("World Cup 2022", "FIFA World Cup", "2022-11-01", "2022-12-31"),
    ("AFCON 2021", "African Cup of Nations", "2022-01-01", "2022-02-28"),
    ("Euro 2020", "UEFA Euro", "2021-06-01", "2021-07-31"),
    ("Copa América 2021", "Copa América", "2021-06-01", "2021-07-31"),
    ("Gold Cup 2021", "Gold Cup", "2021-07-01", "2021-08-31"),
    ("AFCON 2019", "African Cup of Nations", "2019-06-01", "2019-07-31"),
    ("Copa América 2019", "Copa América", "2019-06-01", "2019-07-31"),
    ("Gold Cup 2019", "Gold Cup", "2019-06-01", "2019-07-31"),
    ("Asian Cup 2019", "AFC Asian Cup", "2019-01-01", "2019-02-28"),
    ("World Cup 2018", "FIFA World Cup", "2018-06-01", "2018-07-31"),
]


def _groups(m):
    """Real groups from the opening round: teams linked by their first matches, as connected components."""
    first = defaultdict(int)
    edges = []
    for r in m.itertuples():
        if first[r.home_team] < 3 and first[r.away_team] < 3:
            edges.append((r.home_team, r.away_team))
        first[r.home_team] += 1
        first[r.away_team] += 1
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a, b in edges:
        parent[find(a)] = find(b)
    comp = defaultdict(set)
    for a, b in edges:
        comp[find(a)] |= {a, b}
    groups = [sorted(g) for g in comp.values() if 3 <= len(g) <= 6]
    return sorted(groups, key=lambda g: g[0])


def _winner(m, sh):
    f = m.iloc[-1]
    if f.home_score != f.away_score:
        return f.home_team if f.home_score > f.away_score else f.away_team
    s = sh[(sh.date == f.date) & (((sh.home_team == f.home_team) & (sh.away_team == f.away_team)) |
                                   ((sh.home_team == f.away_team) & (sh.away_team == f.home_team)))]
    return s.iloc[0].winner if len(s) else None


def replay(res, sh, label, name, lo, hi, sims=SIMS):
    m = res[(res.tournament == name) & (res.date >= lo) & (res.date <= hi)].sort_values("date")
    if len(m) < 10:
        return None
    start = m.date.min()
    R = model.fit_results(res, start, alpha=0.0005)
    host = m.country.mode().iloc[0] if len(m) else None

    def lam(a, b, neutral, venue=None):
        return model.lambdas(R, a, b, neutral, None, venue or host)

    # 1. every match predicted the day before the tournament began
    rows, ll, br, hit, exact = [], 0.0, 0.0, 0, 0
    for r in m.itertuples():
        lh, la = lam(r.home_team, r.away_team, bool(r.neutral), r.country)
        g = model.score_grid(lh, la, RHO)
        p = model.outcome(g)
        res_i = 0 if r.home_score > r.away_score else 1 if r.home_score == r.away_score else 2
        ll += -math.log(max(p[res_i], 1e-9))
        br += sum((p[k] - (1 if k == res_i else 0)) ** 2 for k in range(3))
        hit += int(int(np.argmax(p)) == res_i)
        flat = sorted(((g[i, j], i, j) for i in range(g.shape[0]) for j in range(g.shape[1])), reverse=True)
        fav = int(np.argmax(p))
        side = lambda i, j: 0 if i > j else 1 if i == j else 2
        pick = next(c for c in flat if side(c[1], c[2]) == fav)
        sc = f"{pick[1]}-{pick[2]}"
        exact += int(sc == f"{r.home_score}-{r.away_score}")
        rows.append({"date": str(r.date.date()), "home": r.home_team, "away": r.away_team, "score": f"{r.home_score}-{r.away_score}",
                     "p": [round(x, 3) for x in p], "predicted": sc, "p_actual": round(p[res_i], 3)})
    n = len(m)
    # 2. the tournament from its real groups
    groups = _groups(m)
    # official group letters from ESPN for this edition, matched by teams (fallback: A, B, C... by first match)
    year = "".join(ch for ch in label if ch.isdigit())[-4:]
    official = data.groups_season(THEMES.get(label, (None, None, None))[2], year) if THEMES.get(label) else {}
    def gname(g, i):
        best = max(official.items(), key=lambda kv: len(set(kv[1]) & set(g)), default=(None, []))
        return best[0] if best[0] and len(set(best[1]) & set(g)) >= max(2, len(g) - 1) else f"Group {chr(65 + i)}"
    in_groups = {t for g in groups for t in g}
    ko_teams = {t for r in m.itertuples() for t in (r.home_team, r.away_team)}
    first_ko = None
    gs_pairs = {frozenset((a, b)) for g in groups for a in g for b in g if a != b}
    for r in m.itertuples():
        if frozenset((r.home_team, r.away_team)) not in gs_pairs:
            first_ko = r.date
            break
    ko_matches = m[m.date >= first_ko] if first_ko is not None else m.iloc[0:0]
    K = len({t for r in ko_matches.itertuples() for t in (r.home_team, r.away_team)})
    K = 2 ** int(math.log2(K)) if K >= 2 else 2 * len(groups)
    title, reach = Counter(), Counter()
    group_first = defaultdict(Counter)
    pos_sum, pts_sum, stage = Counter(), Counter(), defaultdict(Counter)
    for _ in range(sims):
        tables = []
        for g in groups:
            t = {x: [0, 0, 0, random.random()] for x in g}
            for i in range(len(g)):
                for j in range(i + 1, len(g)):
                    a, b = g[i], g[j]
                    if host == b:
                        a, b = b, a
                    lh, la = lam(a, b, a != host)
                    ga, gb = np.random.poisson(lh), np.random.poisson(la)
                    for x, gx, gy in ((a, ga, gb), (b, gb, ga)):
                        t[x][0] += 3 if gx > gy else 1 if gx == gy else 0
                        t[x][1] += gx - gy
                        t[x][2] += gx
            order = sorted(g, key=lambda x: tuple(t[x]), reverse=True)
            group_first[tuple(g)][order[0]] += 1
            for i_, x in enumerate(order):
                pos_sum[x] += i_ + 1
                pts_sum[x] += t[x][0]
            tables.append((order, t))
        firsts = [o[0] for o, _ in tables]
        seconds = [o[1] for o, _ in tables if len(o) > 1]
        rest = sorted(((t[o[k]], o[k]) for o, t in tables for k in range(2, len(o))), key=lambda x: tuple(x[0]), reverse=True)
        q = firsts + seconds + [x for _, x in rest]
        q = q[:K]
        for x in q:
            reach[x] += 1
        # seeded bracket: best group finishers meet the weakest qualifiers first
        bracket = _seed(q)
        rnd_i = 0
        while len(bracket) > 1:
            for x in bracket:
                stage[x][rnd_i] += 1
            rnd_i += 1
            nxt = []
            for k in range(0, len(bracket), 2):
                a, b = bracket[k], bracket[k + 1]
                lh, la = lam(a, b, True)
                ga, gb = np.random.poisson(lh), np.random.poisson(la)
                if ga == gb:
                    ga += np.random.poisson(lh / 3); gb += np.random.poisson(la / 3)
                w = a if ga > gb else b if gb > ga else (a if random.random() < 0.5 else b)
                nxt.append(w)
            bracket = nxt
        title[bracket[0]] += 1
        stage[bracket[0]][rnd_i] += 1
    winner = _winner(m, sh)
    ranked = [t for t, _ in title.most_common()]
    all_teams = sorted(in_groups or ko_teams)
    rank_of = {t: i + 1 for i, t in enumerate(sorted(all_teams, key=lambda t: -title[t]))}
    actual_gw = {}
    for g in groups:
        sub = m[m.home_team.isin(g) & m.away_team.isin(g)]
        t = {x: [0, 0, 0] for x in g}
        for r in sub.itertuples():
            for x, gx, gy in ((r.home_team, r.home_score, r.away_score), (r.away_team, r.away_score, r.home_score)):
                t[x][0] += 3 if gx > gy else 1 if gx == gy else 0
                t[x][1] += gx - gy
                t[x][2] += gx
        actual_gw[tuple(g)] = max(g, key=lambda x: tuple(t[x]))
    grp = []
    for g in groups:
        pred = group_first[tuple(g)].most_common(1)[0][0]
        grp.append({"name": gname(g, groups.index(g)), "teams": g, "predicted": pred, "p": round(100 * group_first[tuple(g)][pred] / sims, 1),
                    "actual": actual_gw[tuple(g)], "hit": pred == actual_gw[tuple(g)]})
    # actual knockout path: rounds in date order (a third-place play-off, if any, is dropped)
    ko = list(ko_matches.itertuples())
    sizes, s_ = [], K // 2
    while s_ >= 1:
        sizes.append(s_)
        s_ //= 2
    if len(ko) == K and len(ko) >= 2:
        ko = ko[:-2] + ko[-1:]
    reached = Counter()
    i0 = 0
    for r_i, sz in enumerate(sizes):
        for r in ko[i0:i0 + sz]:
            reached[r.home_team] = max(reached[r.home_team], r_i + 1)
            reached[r.away_team] = max(reached[r.away_team], r_i + 1)
        i0 += sz
    if winner:
        reached[winner] = len(sizes) + 1
    names = {1: f"Last {K}", **{i + 1: n for i, n in enumerate([f"Last {K}"] + [f"Last {K // 2 ** k}" for k in range(1, len(sizes))])}}
    stage_names = []
    for k in range(len(sizes)):
        left = K // 2 ** k
        stage_names.append({16: "Last 16", 8: "Quarter-finals", 4: "Semi-finals", 2: "Final", 32: "Last 32", 64: "Last 64"}.get(left, f"Last {left}"))
    stage_names.append("Winner")
    # per group: predicted finishing order vs the real table
    group_detail = []
    for gi, g in enumerate(groups):
        sub = m[m.home_team.isin(g) & m.away_team.isin(g)]
        t = {x: [0, 0, 0] for x in g}
        for r in sub.itertuples():
            for x, gx, gy in ((r.home_team, r.home_score, r.away_score), (r.away_team, r.away_score, r.home_score)):
                t[x][0] += 3 if gx > gy else 1 if gx == gy else 0
                t[x][1] += gx - gy
                t[x][2] += gx
        actual_order = sorted(g, key=lambda x: tuple(t[x]), reverse=True)
        pred_order = sorted(g, key=lambda x: pos_sum[x])
        group_detail.append({"name": gname(g, gi), "teams": [{
            "team": x, "flag": geo.flag(x), "pred_pos": pred_order.index(x) + 1, "avg_pos": round(pos_sum[x] / sims, 2),
            "exp_pts": round(pts_sum[x] / sims, 1), "p_first": round(100 * group_first[tuple(g)][x] / sims, 1),
            "p_ko": round(100 * reach[x] / sims, 1), "pos": actual_order.index(x) + 1, "pts": t[x][0], "gd": t[x][1], "gf": t[x][2],
            "reached": stage_names[min(reached.get(x, 0), len(stage_names)) - 1] if reached.get(x) else "Group stage",
        } for x in pred_order], "matches": [{"home": r.home_team, "away": r.away_team, "score": f"{r.home_score}-{r.away_score}",
                                              "date": str(r.date.date())} for r in sub.itertuples()]})
    group_detail.sort(key=lambda d: (len(d["name"]), d["name"]))
    path = []
    for x in sorted(all_teams, key=lambda x: -title[x])[:16]:
        path.append({"team": x, "flag": geo.flag(x),
                     "odds": [round(100 * stage[x][k] / sims, 1) for k in range(len(stage_names))],
                     "reached": stage_names[min(reached.get(x, 0), len(stage_names)) - 1] if reached.get(x) else "Group stage"})
    theme = THEMES.get(label, ("#06392b", "#e8b422", None))
    upsets = sorted([r for r in rows if r["p_actual"] < 0.25 and r["score"].split("-")[0] != r["score"].split("-")[1]],
                    key=lambda r: r["p_actual"])[:5]
    return {
        "label": label, "start": str(start.date()), "teams": len(all_teams), "matches": n, "host": host,
        "winner": winner, "winner_title_pct": round(100 * title.get(winner, 0) / sims, 1) if winner else None,
        "winner_rank": rank_of.get(winner), "favourites": [{"team": t, "pct": round(100 * c / sims, 1)} for t, c in title.most_common(6)],
        "accuracy": round(hit / n, 3), "logloss": round(ll / n, 3), "brier": round(br / n, 3), "exact": exact,
        "coin_logloss": round(math.log(3), 3), "groups": grp, "group_hits": sum(g["hit"] for g in grp),
        "upsets": upsets, "knockout_size": K, "match_rows": rows,
        "group_detail": group_detail, "path": path, "stage_names": stage_names,
        "theme": {"primary": theme[0], "accent": theme[1]}, "logo": data.league_logo(theme[2]) if theme[2] else None,
        "winner_flag": geo.flag(winner) if winner else None,
        "favourites_flags": {f: geo.flag(f) for f, _ in title.most_common(6)},
    }


def _seed(q):
    """Standard seeding of a power-of-two bracket: 1 v N, 2 v N-1, ... placed so the top seeds meet last."""
    n = len(q)
    order = [0]
    while len(order) < n:
        m = len(order) * 2
        order = [x for i in order for x in (i, m - 1 - i)]
    return [q[i] for i in order]


def run(force=False):
    if not force and os.path.exists(PATH) and time.time() - os.path.getmtime(PATH) < 7 * 24 * 3600:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f)
    res = data.results()
    sh = data.shootouts()
    out = []
    for label, name, lo, hi in TOURNAMENTS:
        try:
            r = replay(res, sh, label, name, lo, hi)
            if r:
                out.append(r)
        except Exception as e:
            print(f"[intl history] {label} failed:", e, flush=True)
    tot = sum(r["matches"] for r in out)
    summary = {"tournaments": len(out), "matches": tot,
               "accuracy": round(sum(r["accuracy"] * r["matches"] for r in out) / tot, 3) if tot else None,
               "logloss": round(sum(r["logloss"] * r["matches"] for r in out) / tot, 3) if tot else None,
               "winner_top3": sum(1 for r in out if r["winner_rank"] and r["winner_rank"] <= 3),
               "winner_top1": sum(1 for r in out if r["winner_rank"] == 1),
               "group_hits": sum(r["group_hits"] for r in out), "groups": sum(len(r["groups"]) for r in out)}
    res_ = {"summary": summary, "tournaments": out, "built": time.time()}
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(res_, f)
    return res_
