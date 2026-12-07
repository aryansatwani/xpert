"""The international football engine: one model (results + squad value + player form), match predictions,
tournament and group simulations, and a track record of every prediction made before kickoff.
"""
import json
import math
import os
import random
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import data, geo, model

SIMS = 10000
ALPHA = 0.0005
TRACK = os.path.join(os.environ.get("DATA_DIR", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "track", "intl")
HOSTS = {"afc.asian.cup": "Saudi Arabia"}
_cache = {}


# ------------------------------------------------------------------ the model
MIN_SQUADS = 30


def _followed_teams():
    teams = set()
    for slug in data.COMPETITIONS:
        try:
            gs, _ = data.groups(slug)
        except Exception:
            gs = {}
        fx = data.fixtures(slug)
        if not fx and not any(gs.values()):
            continue
        for g in gs.values():
            teams |= {t for t in g if t and t != "TBD"}
        for f in fx:
            teams |= {f["home"], f["away"]}
    return sorted(t for t in teams if t and t != "TBD")


def build(force=False):
    """Fit everything (cached 6 hours). Backtest weights are re-learned at most once a week."""
    hit = _cache.get("engine")
    if hit and not force and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    res = data.results()
    R = model.fit_results(res, pd.Timestamp.utcnow().tz_localize(None) + pd.Timedelta(days=1), alpha=ALPHA)
    # squads for every nation in a followed competition, plus everyone active this year (for the honest test)
    recent = res[res.date >= pd.Timestamp.utcnow().tz_localize(None) - pd.Timedelta(days=200)]
    active = (recent.home_team.value_counts().add(recent.away_team.value_counts(), fill_value=0))
    teams = sorted(set(_followed_teams()) | set(active[active >= 2].index))
    sq = data.squads(teams, with_players=True)
    feats = model.squad_features(sq)
    Z = model._z(feats)
    bt = _load_backtest()
    # never learn the squad weights from a build that has no squads (it would set them to zero)
    blind = len(feats) < MIN_SQUADS
    if not bt or (not blind and (force or not bt.get("test_with_squads") or time.time() - bt.get("t", 0) > 7 * 24 * 3600)):
        try:
            bt = model.backtest(res, sq)
            bt["t"] = time.time()
            if not blind:
                _save_backtest(bt)
        except Exception as e:
            print("[intl] backtest failed:", e, flush=True)
            bt = bt or {"params": {"value": 0.1, "form": 0.1, "rho": -0.05}}
    P = bt["params"]
    adj = model.make_adj(Z, P["value"], P["form"])
    sh = data.shootouts()
    pens = Counter(sh.winner)
    pen_games = Counter(list(sh.home_team) + list(sh.away_team))
    E = {"R": R, "Z": Z, "feats": feats, "adj": adj, "params": P, "backtest": bt, "results": res,
         "pens": pens, "pen_games": pen_games, "built": time.time(), "squads": sq,
         # last match any squad player's form covers: shows users when FotMob data has gone stale
         "squads_to": max((m["date"] for s in sq.values() if s for p in s["players"] for m in p.get("matches", []) if m["date"]),
                          default=None)}
    _cache["engine"] = (time.time(), E)
    return E


def _bt_path():
    os.makedirs(TRACK, exist_ok=True)
    return os.path.join(TRACK, "backtest.json")


def _load_backtest():
    try:
        with open(_bt_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _save_backtest(bt):
    with open(_bt_path(), "w", encoding="utf-8") as f:
        json.dump(bt, f)


def predict(E, home, away, neutral=True, venue=None):
    lh, la = model.lambdas(E["R"], home, away, neutral, E["adj"], venue)
    g = model.score_grid(lh, la, E["params"]["rho"])
    h, d, a = model.outcome(g)
    flat = [(g[i, j], i, j) for i in range(g.shape[0]) for j in range(g.shape[1])]
    top = sorted(flat, reverse=True)[:5]
    fav = 0 if h >= max(d, a) else 1 if d >= a else 2
    side = lambda i, j: 0 if i > j else 1 if i == j else 2
    pick = next(c for c in sorted(flat, reverse=True) if side(c[1], c[2]) == fav)
    # if it's a knockout tie: extra time (a third of the expected goals), then penalties from each side's shootout record
    ge = model.score_grid(lh / 3, la / 3, 0.0)
    eh, ed, ea = model.outcome(ge)
    ph, pa_ = shootout_odds(E, home), shootout_odds(E, away)
    pen_home = ph / (ph + pa_)
    ko = {"extra_time": round(d, 4), "penalties": round(d * ed, 4), "pen_home": round(pen_home, 3),
          "advance_home": round(h + d * (eh + ed * pen_home), 4), "advance_away": round(a + d * (ea + ed * (1 - pen_home)), 4),
          "record_home": shootout_record(E, home), "record_away": shootout_record(E, away)}
    return {"home": home, "away": away, "neutral": neutral, "xg_home": round(lh, 2), "xg_away": round(la, 2), "knockout": ko,
            "p_home": round(h, 4), "p_draw": round(d, 4), "p_away": round(a, 4), "score": f"{pick[1]}-{pick[2]}",
            "top_scores": [{"score": f"{i}-{j}", "p": round(float(p), 3)} for p, i, j in top],
            "over25": round(float(sum(g[i, j] for i in range(g.shape[0]) for j in range(g.shape[1]) if i + j > 2)), 3),
            "btts": round(float(1 - g[0, :].sum() - g[:, 0].sum() + g[0, 0]), 3)}


def shootout_odds(E, team):
    """Chance of winning a shootout against an average side: the team's record, shrunk hard towards 50%."""
    return (E["pens"].get(team, 0) + 5) / (E["pen_games"].get(team, 0) + 10)


def shootout_record(E, team):
    return {"won": int(E["pens"].get(team, 0)), "played": int(E["pen_games"].get(team, 0))}


def strength(E, team):
    R = E["R"]
    i = R["idx"].get(team)
    att = float(R["att"][i]) if i is not None else 0.0
    dfn = float(R["dfn"][i]) if i is not None else 0.0
    zv, zf = E["Z"]["value"].get(team, 0.0), E["Z"]["form"].get(team, 0.0)
    squad = 0.5 * (E["params"]["value"] * zv + E["params"]["form"] * zf)
    return {"team": team, "attack": att, "defence": dfn, "squad_adj": squad, "net": att + dfn + 2 * squad,
            "value_z": zv, "form_z": zf, "matches_weight": float(R["n_eff"][i]) if i is not None else 0.0}


# ------------------------------------------------------------------ simulation helpers
class Sim:
    """Fast match sampling with cached expected goals per pairing. The host plays at home; everything else neutral."""

    def __init__(self, E, host=None):
        self.E, self.host, self.cache = E, host, {}

    def lam(self, a, b, neutral):
        k = (a, b, neutral)
        if k not in self.cache:
            self.cache[k] = model.lambdas(self.E["R"], a, b, neutral, self.E["adj"], self.host)
        return self.cache[k]

    def _sides(self, a, b, neutral):
        """(home, away, neutral, swapped): the host is always treated as the home side."""
        if neutral is None:
            if self.host and b == self.host:
                return b, a, False, True
            return a, b, not (self.host and a == self.host), False
        return a, b, neutral, False

    def play(self, a, b, neutral=None):
        h, w, nt, swapped = self._sides(a, b, neutral)
        lh, la = self.lam(h, w, nt)
        gh, gw = int(np.random.poisson(lh)), int(np.random.poisson(la))
        rho = self.E["params"]["rho"]
        if rho < 0 and gh + gw == 1 and random.random() < -rho:   # Dixon-Coles: a little more weight on 0-0
            gh = gw = 0
        return (gw, gh) if swapped else (gh, gw)

    def knockout(self, a, b):
        ga, gb = self.play(a, b)
        if ga != gb:
            return a if ga > gb else b
        h, w, nt, swapped = self._sides(a, b, None)
        lh, la = self.lam(h, w, nt)
        eh, ew = np.random.poisson(lh / 3), np.random.poisson(la / 3)      # 30 minutes of extra time
        ea, eb = (ew, eh) if swapped else (eh, ew)
        if ea != eb:
            return a if ea > eb else b
        # penalties: each side's historical shootout record, shrunk hard towards 50/50
        pa = (self.E["pens"].get(a, 0) + 5) / (self.E["pen_games"].get(a, 0) + 10)
        pb = (self.E["pens"].get(b, 0) + 5) / (self.E["pen_games"].get(b, 0) + 10)
        return a if random.random() < pa / (pa + pb) else b


def _table(teams, results):
    t = {x: {"pts": 0, "gd": 0, "gf": 0, "p": 0, "w": 0, "d": 0, "l": 0} for x in teams}
    for a, b, ga, gb in results:
        for x, gx, gy in ((a, ga, gb), (b, gb, ga)):
            if x not in t:
                continue
            r = t[x]
            r["p"] += 1; r["gf"] += gx; r["gd"] += gx - gy
            if gx > gy:
                r["pts"] += 3; r["w"] += 1
            elif gx == gy:
                r["pts"] += 1; r["d"] += 1
            else:
                r["l"] += 1
    return t


def _rank(t, noise):
    return sorted(t, key=lambda x: (t[x]["pts"], t[x]["gd"], t[x]["gf"], noise.get(x, 0)), reverse=True)


# ------------------------------------------------------------------ tournaments (groups + knockouts)
# Official AFC Asian Cup 2027 bracket (Wikipedia, "2027 AFC Asian Cup" - knockout stage). Listed in bracket order so
# neighbouring winners meet: QF46 = W37 v W39, QF45 = W38 v W41, QF47 = W44 v W43, QF48 = W40 v W42; SF W46 v W45, W47 v W48.
# "3B" = the third-placed team drawn against the winner of group B (decided by the allocation table below).
R16 = [("2A", "2C", 37), ("1D", "3D", 39), ("1B", "3B", 38), ("1F", "2E", 41),
       ("1C", "3C", 44), ("1E", "2D", 43), ("1A", "3A", 40), ("2B", "2F", 42)]
QF_NO = [46, 45, 47, 48]
SF_NO = [49, 50]
# which qualified third-placed groups -> the third each group winner (A, B, C, D) plays
THIRD_ALLOC = {
    "ABCD": "CDAB", "ABCE": "CABE", "ABCF": "CABF", "ABDE": "DABE", "ABDF": "DABF", "ABEF": "EABF",
    "ACDE": "CDAE", "ACDF": "CDAF", "ACEF": "CAFE", "ADEF": "DAFE", "BCDE": "CDBE", "BCDF": "CDBF",
    "BCEF": "ECBF", "BDEF": "EDBF", "CDEF": "CDFE",
}


def simulate_tournament(E, slug, sims=SIMS):
    gs, std = data.groups(slug)
    fx = data.fixtures(slug)
    gs = {k: v for k, v in gs.items() if v}
    if not gs:
        return {"error": "Groups not drawn yet."}
    host = HOSTS.get(slug)
    sim = Sim(E, host)
    letters = sorted(gs)
    played = [(f["home"], f["away"], f["hs"], f["as"]) for f in fx if f["state"] == "post" and f["hs"] is not None]
    done = {(a, b) for a, b, _, _ in played} | {(b, a) for a, b, _, _ in played}
    # TBD slots (playoff winners not known yet) play as an average side of this tournament's weakest seeds
    fixtures_left = {}
    for g, teams in gs.items():
        left = []
        for i in range(len(teams)):
            for j in range(i + 1, len(teams)):
                a, b = teams[i], teams[j]
                if (a, b) in done:
                    continue
                f = next((x for x in fx if {x["home"], x["away"]} == {a, b}), None)
                if f:
                    a, b = f["home"], f["away"]
                left.append((a, b))
        fixtures_left[g] = left

    counts = defaultdict(Counter)
    pos = defaultdict(Counter)
    exp_pts = Counter()
    # bracket[round][match] = (Counter side A, Counter side B, Counter winner)
    bracket = defaultdict(lambda: defaultdict(lambda: (Counter(), Counter(), Counter())))
    for _ in range(sims):
        tables, thirds = {}, []
        for g in letters:
            res = [r for r in played if r[0] in gs[g] and r[1] in gs[g]]
            for a, b in fixtures_left[g]:
                ga, gb = sim.play(a, b)
                res.append((a, b, ga, gb))
            t = _table(gs[g], res)
            order = _rank(t, {x: random.random() for x in t})
            tables[g] = order
            for i, x in enumerate(order):
                pos[x][i + 1] += 1
                exp_pts[x] += t[x]["pts"]
            if len(order) >= 3:
                thirds.append((t[order[2]]["pts"], t[order[2]]["gd"], t[order[2]]["gf"], random.random(), order[2], g))
        best3 = sorted(thirds, reverse=True)[:4] if len(letters) == 6 else []
        L = lambda g: g.split()[-1][:1].upper()          # "Group A" -> "A"
        slot = {f"{i + 1}{L(g)}": tables[g][i] for g in letters for i in range(min(3, len(tables[g])))}
        if len(letters) == 6:
            third_of = {L(x[5]): x[4] for x in best3}
            alloc = THIRD_ALLOC["".join(sorted(third_of))]
            for w_letter, t_letter in zip("ABCD", alloc):
                slot[f"3{w_letter}"] = third_of[t_letter]
            r16 = [(slot[s1], slot[s2]) for s1, s2, _ in R16]
            qualified = [x for p in r16 for x in p]
        else:   # other formats: top two of each group, paired across neighbouring groups
            qualified = [tables[g][i] for g in letters for i in range(2)]
            r16 = [(qualified[k], qualified[k + 3 if k % 4 == 0 else k + 1]) for k in range(0, len(qualified), 2)]
        for x in qualified:
            counts[x]["ko"] += 1
        rnd = r16
        stage_names = ["qf", "sf", "final", "title"] if len(rnd) == 8 else ["sf", "final", "title"] if len(rnd) == 4 else ["final", "title"]
        for ri, st in enumerate(stage_names):
            winners = [sim.knockout(a, b) for a, b in rnd]
            for mi, ((a, b), w) in enumerate(zip(rnd, winners)):
                sa, sb, sw = bracket[ri][mi]
                sa[a] += 1; sb[b] += 1; sw[w] += 1
            for w in winners:
                counts[w][st] += 1
            rnd = [(winners[k], winners[k + 1]) for k in range(0, len(winners) - 1, 2)]
            if not rnd:
                break
    pct = lambda n: round(100 * n / sims, 1)
    out_groups = {}
    for g in letters:
        rows = []
        for x in gs[g]:
            st = strength(E, x)
            rows.append({"team": x, "first": pct(pos[x][1]), "second": pct(pos[x][2]), "third": pct(pos[x][3]),
                         "ko": pct(counts[x]["ko"]), "qf": pct(counts[x].get("qf", 0)), "sf": pct(counts[x].get("sf", 0)),
                         "final": pct(counts[x]["final"]), "title": pct(counts[x]["title"]),
                         "exp_pts": round(exp_pts[x] / sims, 2), "rating": round(st["net"], 2), "tbd": x == "TBD",
                         "played": std.get(x, {}).get("gamesPlayed")})
        out_groups[g] = sorted(rows, key=lambda r: (-r["first"] - r["second"], -r["title"]))
    matches = []
    for f in fx:
        if f["home"] == "TBD" or f["away"] == "TBD":
            continue
        neutral = not (host and f["home"] == host)
        p = predict(E, f["home"], f["away"], neutral, host)
        matches.append({**{k: f[k] for k in ("id", "date", "state", "status", "home_display", "away_display", "home_logo",
                                            "away_logo", "hs", "as", "venue", "postponed")}, "prediction": p})
    title = sorted(((r["title"], r["team"]) for rows in out_groups.values() for r in rows), reverse=True)
    try:
        ins = insights(E, gs, host, {x: pos_of(out_groups, x) for g in letters for x in gs[g]})
    except Exception as e:
        print("[intl] insights failed:", e, flush=True)
        ins = None
    return {"slug": slug, "name": data.COMPETITIONS[slug][0], "kind": "tournament", "groups": out_groups, "insights": ins,
            "favourites": [{"team": t, "title": p} for p, t in title[:8]], "matches": matches, "host": host, "sims": sims,
            "format_note": "Top 2 per group + 4 best third-placed teams reach the round of 16" if len(letters) == 6 else "Top 2 per group reach the knockouts",
            "bracket": _bracket_out(E, bracket, sims, host, len(letters) == 6)}


def _slot_label(s):
    if s[0] == "3":
        opts = {"A": "C/D/E", "B": "A/C/D", "C": "A/B/F", "D": "B/E/F"}[s[1]]
        return f"3rd {opts}"
    return f"{'Winner' if s[0] == '1' else 'Runner-up'} {s[1]}"


ROUND_NAMES = {8: "Round of 16", 4: "Quarter-finals", 2: "Semi-finals", 1: "Final"}


def _bracket_out(E, bracket, sims, host, r16_fixed):
    """Per bracket slot: likeliest occupants of each side, the likeliest winner, and that pairing's odds."""
    top = lambda c, k=3: [{"team": t, "p": round(100 * n / sims, 1), "flag": geo.flag(t)} for t, n in c.most_common(k)]
    rounds = []
    for ri in sorted(bracket):
        ms = bracket[ri]
        matches = []
        for mi in sorted(ms):
            sa, sb, sw = ms[mi]
            a, b = (sa.most_common(1) or [(None, 0)])[0][0], (sb.most_common(1) or [(None, 0)])[0][0]
            pair = None
            if a and b:
                p = predict(E, a, b, not (host and a == host), host)
                pair = {"home": a, "away": b, "advance_home": p["knockout"]["advance_home"], "score": p["score"],
                        "penalties": p["knockout"]["penalties"]}
            slot = None
            if r16_fixed and ri == 0 and mi < len(R16):
                slot = f"M{R16[mi][2]} · {_slot_label(R16[mi][0])} v {_slot_label(R16[mi][1])}"
            elif r16_fixed and ri == 1 and mi < 4:
                a_, b_ = R16[2 * mi][2], R16[2 * mi + 1][2]
                slot = f"M{QF_NO[mi]} · W{a_} v W{b_}"
            elif r16_fixed and ri == 2 and mi < 2:
                slot = f"M{SF_NO[mi]} · W{QF_NO[2 * mi]} v W{QF_NO[2 * mi + 1]}"
            elif r16_fixed and ri == 3:
                slot = "M51 · Final"
            matches.append({"slot": slot, "side_a": top(sa), "side_b": top(sb), "winner": top(sw), "likely": pair})
        rounds.append({"name": ROUND_NAMES.get(len(ms), f"Round {ri + 1}"), "matches": matches})
    champ = Counter()
    if rounds:
        last = bracket[max(bracket)][0][2]
        champ = last
    return {"rounds": rounds, "champion": top(champ, 5)}


def simulate_groups(E, slug, sims=SIMS):
    """League/qualifying phase: finishing chances per group, using the played results."""
    gs, std = data.groups(slug)
    fx = data.fixtures(slug)
    gs = {k: [t for t in v if t and t != "TBD"] for k, v in gs.items() if v}
    if not gs:
        return {"error": "No groups listed right now."}
    sim = Sim(E)
    played = [(f["home"], f["away"], f["hs"], f["as"]) for f in fx if f["state"] == "post" and f["hs"] is not None]
    out = {}
    remaining_total = 0
    for g, teams in gs.items():
        ts = set(teams)
        left = [(f["home"], f["away"], f["neutral"]) for f in fx if f["state"] != "post" and not f.get("postponed")
                and f["home"] in ts and f["away"] in ts]
        remaining_total += len(left)
        # standings from ESPN for the season so far (covers results before our fixture window)
        base = {t: {"pts": int(std.get(t, {}).get("points") or 0), "gd": int(std.get(t, {}).get("pointDifferential") or 0),
                    "gf": int(std.get(t, {}).get("pointsFor") or 0), "p": int(std.get(t, {}).get("gamesPlayed") or 0)} for t in teams}
        pos = defaultdict(Counter)
        for _ in range(sims):
            t = {x: dict(v) for x, v in base.items()}
            for a, b, neutral in left:
                ga, gb = sim.play(a, b, neutral)
                for x, gx, gy in ((a, ga, gb), (b, gb, ga)):
                    t[x]["pts"] += 3 if gx > gy else 1 if gx == gy else 0
                    t[x]["gd"] += gx - gy
                    t[x]["gf"] += gx
            for i, x in enumerate(_rank(t, {x: random.random() for x in t})):
                pos[x][i + 1] += 1
        n = len(teams)
        rows = [{"team": x, "pts": base[x]["pts"], "p": base[x]["p"], "gd": base[x]["gd"],
                 "first": round(100 * pos[x][1] / sims, 1), "top2": round(100 * (pos[x][1] + pos[x][2]) / sims, 1),
                 "last": round(100 * pos[x][n] / sims, 1), "left": sum(1 for a, b, _ in left if x in (a, b))} for x in teams]
        out[g] = sorted(rows, key=lambda r: (-r["first"], -r["top2"], -r["pts"]))
    upcoming = [f for f in fx if f["state"] != "post" and not f.get("postponed")][:40]
    try:
        ins = insights(E, gs, None, {})
    except Exception as e:
        print("[intl] insights failed:", e, flush=True)
        ins = None
    return {"slug": slug, "name": data.COMPETITIONS[slug][0], "kind": "groups", "groups": out, "remaining": remaining_total,
            "insights": ins,
            "matches": [{**{k: f[k] for k in ("id", "date", "state", "status", "home_display", "away_display", "home_logo",
                                              "away_logo", "hs", "as", "venue")}, "prediction": predict(E, f["home"], f["away"], f["neutral"])}
                        for f in upcoming], "sims": sims}


def pos_of(groups, team):
    for rows in groups.values():
        for r in rows:
            if r["team"] == team:
                return r
    return {}


def _p_win(lh, la, rho):
    return model.outcome(model.score_grid(lh, la, rho))[0]


def insights(E, groups, host, rows):
    """Why each team is rated where it is, against the average side in this competition on neutral ground.
    Each factor of the model (results attack / defence, squad value, player form, playing at or near home) is
    switched on alone for that team and turned into percentage points of win chance in one game; then the
    standout players, how hard the group is, recent results and the shootout record."""
    R, P = E["R"], E["params"]
    teams = sorted({t for g in groups.values() for t in g if t and t != "TBD"})
    if not teams:
        return {}
    S = {t: strength(E, t) for t in teams}
    mean = lambda k: sum(S[t][k] for t in teams) / len(teams)
    m_att, m_dfn, m_v, m_f = mean("attack"), mean("defence"), mean("value_z"), mean("form_z")
    sc = R.get("prox_scale", model.PROX_SCALE)
    near = {t: (model._prox(t, host, sc) if host and t != host else 1.0 if host else 0.0) for t in teams}
    m_near = sum(near.values()) / len(teams)
    base = math.exp(R["base"])
    rho = P["rho"]
    p0 = _p_win(base, base, rho)
    pp = lambda dh, da: round(100 * (_p_win(base * math.exp(dh), base * math.exp(da), rho) - p0), 1)
    by_net = sorted(teams, key=lambda t: -S[t]["net"])
    feats = E["feats"]
    res = E["results"]
    out = {}
    for g, members in groups.items():
        ms = [t for t in members if t and t != "TBD"]
        for t in ms:
            s = S[t]
            d_att, d_dfn = s["attack"] - m_att, s["defence"] - m_dfn
            d_v = 0.5 * P["value"] * (s["value_z"] - m_v)
            d_f = 0.5 * P["form"] * (s["form_z"] - m_f)
            if host and t == host:
                d_home = R["home"]
            else:
                d_home = R.get("near", 0.0) * (near[t] - m_near)
            terms = {"attack": (d_att, 0.0), "defence": (0.0, -d_dfn), "value": (d_v, -d_v), "form": (d_f, -d_f),
                     "venue": (d_home, -d_home) if host else (0.0, 0.0)}
            edge = {k: pp(*v) for k, v in terms.items()}
            tot = pp(sum(v[0] for v in terms.values()), sum(v[1] for v in terms.values()))
            opps = [o for o in ms if o != t]
            f = feats.get(t, {})
            mine = res[(res.home_team == t) | (res.away_team == t)].sort_values("date").tail(6).iloc[::-1]
            recent = []
            for r in mine.itertuples(index=False):
                home_ = r.home_team == t
                gf, ga = (r.home_score, r.away_score) if home_ else (r.away_score, r.home_score)
                recent.append({"date": str(r.date)[:10], "opp": r.away_team if home_ else r.home_team,
                               "score": f"{int(gf)}-{int(ga)}", "won": True if gf > ga else False if gf < ga else None,
                               "tournament": r.tournament})
            x = {"group": g, "rank": by_net.index(t) + 1, "field": len(teams), "edge_pp": edge, "edge_total_pp": tot,
                 "host": bool(host and t == host), "near": round(near[t], 2) if host else None,
                 "squad_value": f.get("total_value"), "form": round(f["form"], 2) if f.get("form") else None,
                 "value_z": round(s["value_z"], 2), "form_z": round(s["form_z"], 2),
                 "in_form": [{k: p[k] for k in ("name", "club", "rating", "matches", "goals", "assists", "position")}
                             for p in (f.get("players") or [])[:5]],
                 "group_vs_field": round(sum(S[o]["net"] for o in opps) / len(opps) - mean("net"), 2) if opps else None,
                 "group_rank": sorted(ms, key=lambda u: -S[u]["net"]).index(t) + 1, "group_size": len(ms),
                 "recent": recent, "shootouts": shootout_record(E, t), "path": {k: rows.get(t, {}).get(k) for k in
                                                                                ("ko", "qf", "sf", "final", "title")}}
            x["summary"] = _intl_summary(t, x, host)
            out[t] = x
    return out


def _intl_summary(t, x, host):
    names = {"attack": "their scoring record", "defence": "their defensive record", "value": "squad market value",
             "form": "club form of their players", "venue": "playing at home" if x["host"] else "being close to the host"}
    e = x["edge_pp"]
    neg_names = {**names, "venue": "travelling further than most"}
    pos = sorted([k for k in e if e[k] >= 1.5], key=lambda k: -e[k])
    neg = sorted([k for k in e if e[k] <= -1.5], key=lambda k: e[k])
    tot = x["edge_total_pp"]
    lead = (f"Rated {x['rank']} of {x['field']} here, worth about {tot:+.0f} points of win chance a game "
            f"against the average side in this field")
    bits = []
    if pos:
        bits.append("driven by " + ", ".join(names[k] for k in pos[:3]))
    if neg:
        bits.append("held back by " + ", ".join(neg_names[k] for k in neg[:2]))
    s = lead + (" — " + "; ".join(bits) if bits else "") + "."
    gv = x["group_vs_field"]
    if gv is not None and x["group_size"] > 1:
        s += f" Strongest-to-weakest they're {x['group_rank']} of {x['group_size']} in {x['group']}"
        s += ", a tough group." if gv > 0.15 else ", a kind group." if gv < -0.15 else "."
    if x["in_form"]:
        p = x["in_form"][0]
        s += f" Top club form: {p['name']} ({p['rating']})."
    return s


def competitions(E):
    """Every followed competition with something listed: tournaments first."""
    hit = _cache.get("comps")
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    out = []
    for slug, (label, kind) in data.COMPETITIONS.items():
        try:
            fx = data.fixtures(slug)
            gs, _ = data.groups(slug)
            upcoming = [f for f in fx if f["state"] != "post"]
            if not upcoming:
                continue
            r = simulate_tournament(E, slug) if kind == "tournament" else simulate_groups(E, slug)
            if not r.get("error"):
                r["first_date"] = upcoming[0]["date"]
                r["logo"] = data.league_logo(slug)
                teams = {x["team"] for rows in r["groups"].values() for x in rows} | {f["team"] for f in r.get("favourites", [])}
                r["flags"] = {t: geo.flag(t) for t in teams}
                out.append(r)
        except Exception as e:
            print(f"[intl] {slug} failed:", e, flush=True)
    out.sort(key=lambda r: (r["kind"] != "tournament", r.get("first_date") or ""))
    _cache["comps"] = (time.time(), out)
    snapshot(out)
    return out


# ------------------------------------------------------------------ track record
def _track_path():
    os.makedirs(TRACK, exist_ok=True)
    return os.path.join(TRACK, "predictions.json")


def _read_track():
    try:
        with open(_track_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def snapshot(comps):
    """Save each upcoming match's prediction until kickoff (then it's frozen); settle finished ones."""
    T = _read_track()
    now = datetime.now(timezone.utc)
    for c in comps:
        for m in c.get("matches", []):
            k = str(m["id"])
            ko = datetime.fromisoformat(m["date"].replace("Z", "+00:00")) if m.get("date") else None
            if m["state"] == "pre" and ko and ko > now:
                p = m["prediction"]
                T[k] = {"competition": c["name"], "date": m["date"], "home": p["home"], "away": p["away"],
                        "p": [p["p_home"], p["p_draw"], p["p_away"]], "score": p["score"], "saved": time.time(),
                        **({"result": T[k]["result"]} if k in T and "result" in T[k] else {})}
            elif m["state"] == "post" and k in T and "result" not in T[k] and m.get("hs") is not None:
                T[k]["result"] = [m["hs"], m["as"]]
    with open(_track_path() + ".tmp", "w", encoding="utf-8") as f:
        json.dump(T, f)
    os.replace(_track_path() + ".tmp", _track_path())


def record():
    T = _read_track()
    rows = [v for v in T.values() if "result" in v]
    if not rows:
        return {"n": 0, "pending": len(T)}
    ll = br = 0.0
    hit = exact = 0
    for r in rows:
        hs, as_ = r["result"]
        res = 0 if hs > as_ else 1 if hs == as_ else 2
        ll += -math.log(max(r["p"][res], 1e-9))
        br += sum((r["p"][k] - (1 if k == res else 0)) ** 2 for k in range(3))
        hit += int(int(np.argmax(r["p"])) == res)
        exact += int(r["score"] == f"{hs}-{as_}")
    n = len(rows)
    return {"n": n, "pending": len(T) - n, "accuracy": round(hit / n, 3), "logloss": round(ll / n, 3), "brier": round(br / n, 3),
            "exact": exact, "recent": sorted(rows, key=lambda r: r["date"], reverse=True)[:20]}


def rankings(E, top=None):
    """Every FIFA nation (anyone who has played World Cup qualifying in the data window), strongest first."""
    rows = []
    feats = E["feats"]
    res = E["results"]
    recent = res[res.date >= res.date.max() - pd.DateOffset(years=model.LOOKBACK_YEARS)]
    wcq = recent[recent.tournament == "FIFA World Cup qualification"]
    fifa = set(wcq.home_team) | set(wcq.away_team)
    confed = model.confederations(res)
    for t in E["R"]["teams"]:
        s = strength(E, t)
        if t not in fifa:
            continue
        f = feats.get(t, {})
        rows.append({**{k: round(v, 3) if isinstance(v, float) else v for k, v in s.items()}, "flag": geo.flag(t),
                     "confed": confed.get(t) or "Other",
                     "squad_value": f.get("total_value"), "form": round(f["form"], 2) if f.get("form") else None,
                     "in_form": [{k: p[k] for k in ("name", "club", "rating", "matches", "goals", "assists", "position")}
                                 for p in (f.get("players") or [])[:5]],
                     "shootouts": shootout_record(E, t)})
    rows.sort(key=lambda r: -r["net"])
    seen = Counter()
    for i, r in enumerate(rows):
        r["rank"] = i + 1
        seen[r["confed"]] += 1
        r["confed_rank"] = seen[r["confed"]]
    return rows[:top] if top else rows
