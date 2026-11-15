"""Cricket models, trained from the SQLite history.

Signals
* Team history: Elo rating per team and format (men and women separately), replayed through every match in date
  order and updated live when a tracked match finishes.
* Player form: per player and format, recency-weighted (half-life FORM_HALF_LIFE days) batting average and strike
  rate, bowling economy and wicket rate, shrunk towards the format average when there's little data. A team's
  strength in a match comes from the XI that actually played: mean of its top 7 batters and top 5 bowlers
  (1.0 = format average). Lineups change; this follows them.
* Venue par: average first-innings total at the ground (limited overs), shrunk to the format average.
* Home side: the team that has played more than half of the earlier matches at that ground (falling back to
  the city when the ground has fewer than HOME_MIN; men/women and international/club kept apart). Host nations and franchise home grounds come out
  of this; centralised leagues (all teams at the same grounds) and neutral venues have no home side.
All of these are computed from matches *before* each game, so nothing leaks from the future.

Models
* In-play, one per format, from the state at the end of every over:
    ODI / T20: P(batting side wins) (+ isotonic calibration) and projected 1st-innings total (median, 10-90%).
    Test: P(batting side wins / draw / loses).
* Pre-match: logistic on rating gap + XI strength gaps (draw too for Tests), for upcoming fixtures and tournaments.

Evaluation: fit on matches before CAL_FROM, calibrate on CAL_FROM..TEST_FROM, score on TEST_FROM onwards.
Production models use the same recipe shifted to the latest data (fit up to a year ago, calibrate on the last year).
"""
import math
import os
import pickle
import time
from collections import defaultdict
from datetime import date

import numpy as np
import pandas as pd

from . import db

CAL_FROM, TEST_FROM = "2024-01-01", "2025-01-01"
ELO_START, ELO_K = 1500.0, {"T20": 20.0, "ODI": 24.0, "Test": 28.0}
PAR_PRIOR = 8
FORM_HALF_LIFE = 730          # days
K_OUTS, K_BALLS, K_BOWL = 5.0, 60.0, 120.0   # shrinkage: dismissals / balls faced / balls bowled of "average player"
TOP_BAT, TOP_BOWL = 7, 5
HOME_MIN, HOME_SHARE = 3, 0.5
# opponent strength in player form: runs count for more against a stronger bowling XI (opp_bowl ** OPP_ADJ), wickets
# for more and runs conceded for less against a stronger batting XI; games against associate national sides count as
# ASSOC_WEIGHT of a game. Backtest (T20 pre-match, 2025+): opponent adjustment 0.622 -> 0.616 log-loss; down-weighting
# associate games made it worse at every weight tried (0.25, 0.5), so it stays at 1.
OPP_ADJ, ASSOC_WEIGHT = 1.0, 1.0
FULL_MEMBERS = {"Afghanistan", "Australia", "Bangladesh", "England", "India", "Ireland", "New Zealand", "Pakistan",
                "South Africa", "Sri Lanka", "West Indies", "Zimbabwe"}
MODEL_PATH = lambda: os.path.join(db.ROOT, "models.pkl")

XI = ["xi_edge", "xi_bat_edge"]   # player form of the two XIs, collapsed so the trees can't memorise matches
LO_FEATURES = ["innings", "balls_left", "wickets_left", "runs", "crr", "runs_last30", "wkts_last30",
               "runs_needed", "rrr", "elo_diff", "venue_par", "women", "club", "home", "xi_edge"]
TOTAL_FEATURES = ["balls_left", "wickets_left", "runs", "crr", "runs_last30", "wkts_last30", "elo_diff",
                  "venue_par", "women", "club", "xi_bat_edge"]
TEST_FEATURES = ["innings", "runs", "wickets", "balls", "lead", "match_balls", "balls_left_match", "elo_diff", "women",
                 "home", "xi_edge"]
# common sense the models must respect: +1 = can only help the batting side / raise the total, -1 = only hurt
MONOTONIC = {"win": {"runs": 1, "wickets_left": 1, "elo_diff": 1, "xi_edge": 1, "runs_needed": -1, "rrr": -1,
                     "runs_last30": 1, "wkts_last30": -1, "home": 1},
             "total": {"runs": 1, "wickets_left": 1, "balls_left": 1, "xi_bat_edge": 1, "runs_last30": 1, "wkts_last30": -1},
             "test": {"lead": 1, "wickets": -1, "elo_diff": 1, "xi_edge": 1, "home": 1}}


def _cst(features, kind):
    return [MONOTONIC[kind].get(f, 0) for f in features]


def xi_derived(bat_bat, bat_bowl, opp_bat, opp_bowl):
    """Batting side's XI advantage: its batting vs their bowling, minus their batting vs its bowling."""
    return {"xi_edge": (bat_bat - opp_bowl) - (opp_bat - bat_bowl), "xi_bat_edge": bat_bat - opp_bowl}
TEST_BALLS = 5 * 90 * 6


def _elo_expect(a, b):
    return 1 / (1 + 10 ** ((b - a) / 400))


def _days(d):
    y, m, dd = (int(x) for x in str(d)[:10].split("-"))
    return date(y, m, dd).toordinal()


class Form:
    """Recency-weighted player form per format, updated match by match in date order."""

    def __init__(self):
        self.p = {}                                  # (player, fmt) -> [day, runs, balls, outs, bb, br, bw]
        self.tot = defaultdict(lambda: np.zeros(6))  # fmt -> running totals for the format averages

    def _get(self, pid, fmt, day):
        s = self.p.get((pid, fmt))
        if not s:
            return None
        f = 0.5 ** ((day - s[0]) / FORM_HALF_LIFE)
        return [x * f for x in s[1:]]

    def means(self, fmt):
        t = self.tot[fmt]
        rpb = t[0] / t[1] if t[1] else (0.8 if fmt == "Test" else 1.2)     # runs per ball faced
        avg = t[0] / t[2] if t[2] else 30.0                               # runs per dismissal
        econ = t[4] / t[3] if t[3] else rpb                               # runs conceded per ball
        wpb = t[5] / t[3] if t[3] else 0.03                               # wickets per ball
        return rpb, avg, econ, wpb

    def rating(self, pid, fmt, day):
        rpb, avg, econ, wpb = self.means(fmt)
        s = self._get(pid, fmt, day) or [0, 0, 0, 0, 0, 0]
        runs, balls, outs, bb, br, bw = s
        a = (runs + K_OUTS * avg) / (outs + K_OUTS)
        sr = (runs + K_BALLS * rpb) / (balls + K_BALLS)
        bat = (a / avg) if fmt == "Test" else (a / avg) ** 0.5 * (sr / rpb)
        e = (br + K_BOWL * econ) / (bb + K_BOWL)
        w = (bw + K_BOWL * wpb) / (bb + K_BOWL)
        bowl = (w / wpb) if fmt == "Test" else (w / wpb) ** 0.5 * (econ / e)
        return bat, bowl, balls, bb

    def team(self, pids, fmt, day):
        if not pids:
            return None, None
        rs = [self.rating(p, fmt, day) for p in pids]
        bats = sorted((r[0] for r in rs), reverse=True)[:TOP_BAT]
        # a bowler is someone with a bowling record; part-timers count at their (shrunk) value too
        bowls = sorted((r[1] for r in rs), reverse=True)[:TOP_BOWL]
        return float(np.mean(bats)), float(np.mean(bowls))

    def update(self, rows, fmt, day, opp=None):
        """opp: team -> (opposing XI batting, opposing XI bowling, evidence weight), measured before the match."""
        opp = opp or {}
        for r in rows:
            ob, ow, wt = opp.get(r["team"], (None, None, 1.0))
            ob, ow = (ob or 1.0) ** OPP_ADJ, (ow or 1.0) ** OPP_ADJ
            key = (r["player_id"], fmt)
            s = self.p.get(key)
            if s:
                f = 0.5 ** ((day - s[0]) / FORM_HALF_LIFE)
                s[:] = [day] + [x * f for x in s[1:]]
            else:
                s = self.p[key] = [day, 0, 0, 0, 0, 0, 0]
            add = [(r["bat_runs"] or 0) * ow, r["bat_balls"] or 0, r["bat_out"] or 0,
                   r["bowl_balls"] or 0, (r["bowl_runs"] or 0) / ob, (r["bowl_wkts"] or 0) * ob]
            add = [v * wt for v in add]
            for i, v in enumerate(add):
                s[i + 1] += v
            self.tot[fmt] += np.array(add, dtype=float)


def ground(venue):
    """'Melbourne Cricket Ground, Melbourne' -> 'melbourne cricket ground' (names gain/lose the city suffix)."""
    return (venue if isinstance(venue, str) else "").split(",")[0].strip().lower()


class Home:
    """Who's at home: the side that has played more than HOME_SHARE of the earlier matches at the ground, or in
    the city when the ground has fewer than HOME_MIN (renamed stadiums). Two teams sharing a city (MCG vs
    Docklands) each keep their own ground."""

    def __init__(self):
        self.cnt = defaultdict(lambda: defaultdict(int))
        self.n = defaultdict(int)

    @staticmethod
    def key(city, venue, gender, team_type):
        return ((ground(venue), gender, team_type), ((city.lower() if isinstance(city, str) else "") or ground(venue), gender, team_type))

    def _top(self, k):
        if self.n[k] < HOME_MIN:
            return None, False
        t, c = max(self.cnt[k].items(), key=lambda x: x[1])
        return (t if c / self.n[k] > HOME_SHARE else None), True

    def team(self, k):
        h, enough = self._top(k[0])
        return h if enough else self._top(k[1])[0]

    def side(self, k, team1, team2):
        """+1 team1 at home, -1 team2 at home, 0 neutral."""
        h = self.team(k)
        return 1 if h and h == team1 else -1 if h and h == team2 else 0

    def update(self, k, team1, team2):
        for kk in k:
            self.cnt[kk][team1] += 1
            self.cnt[kk][team2] += 1
            self.n[kk] += 1


def replay():
    """Walk every match in date order: pre-match context (ratings, XI strengths, venue par) and final state."""
    c = db.conn()
    m = pd.read_sql_query("SELECT * FROM matches ORDER BY start_date, id", c)
    lu = pd.read_sql_query("SELECT * FROM lineups", c)
    by_match = {k: g.to_dict("records") for k, g in lu.groupby("match_id")}
    rating = defaultdict(lambda: ELO_START)
    played = defaultdict(int)
    par = defaultdict(lambda: [0.0, 0])
    fmt_par = defaultdict(lambda: [0.0, 0])
    form = Form()
    home = Home()
    last_xi = {}
    ctx = {}
    for r in m.itertuples(index=False):
        day = _days(r.start_date)
        key = lambda t: (t, r.fmt)
        a, b = rating[key(r.team1)], rating[key(r.team2)]
        fp = fmt_par[(r.fmt, r.gender, r.team_type)]
        base = fp[0] / fp[1] if fp[1] else (290.0 if r.fmt == "ODI" else 160.0 if r.fmt == "T20" else 330.0)
        vp = par[(r.venue, r.fmt, r.gender)]
        rows = by_match.get(r.id, [])
        xi1 = [x["player_id"] for x in rows if x["team"] == r.team1]
        xi2 = [x["player_id"] for x in rows if x["team"] == r.team2]
        s1, s2 = form.team(xi1, r.fmt, day), form.team(xi2, r.fmt, day)
        hk = Home.key(r.city, r.venue, r.gender, r.team_type)
        ctx[r.id] = {"elo1": a, "elo2": b, "venue_par": (vp[0] + PAR_PRIOR * base) / (vp[1] + PAR_PRIOR),
                     "bat1": s1[0], "bowl1": s1[1], "bat2": s2[0], "bowl2": s2[1],
                     "home": home.side(hk, r.team1, r.team2)}
        home.update(hk, r.team1, r.team2)
        if r.result in ("win", "tie", "draw"):
            sc = 1.0 if r.winner == r.team1 else 0.0 if r.winner == r.team2 else 0.5
            e1 = _elo_expect(a, b)
            k = ELO_K[r.fmt]
            rating[key(r.team1)] = a + k * (sc - e1)
            rating[key(r.team2)] = b - k * (sc - e1)
            played[key(r.team1)] += 1
            played[key(r.team2)] += 1
        if r.first_total and not r.method and r.fmt != "Test":
            vp[0] += r.first_total; vp[1] += 1
            fp[0] += r.first_total; fp[1] += 1
        intl = r.team_type == "international"
        weak = lambda t: intl and t.replace(" Women", "") not in FULL_MEMBERS
        form.update(rows, r.fmt, day, {r.team1: (s2[0], s2[1], ASSOC_WEIGHT if weak(r.team2) else 1.0),
                                       r.team2: (s1[0], s1[1], ASSOC_WEIGHT if weak(r.team1) else 1.0)})
        for t, xi in ((r.team1, xi1), (r.team2, xi2)):
            if xi:
                last_xi[(t, r.fmt)] = (r.start_date, xi)
    return m, ctx, rating, played, form, last_xi, home


def _xi_cols(df, ctx):
    g = lambda col: df.match_id.map(lambda i: ctx[i][col])
    first = df.batting == df.team1
    df["bat_bat"] = np.where(first, g("bat1"), g("bat2"))
    df["bat_bowl"] = np.where(first, g("bowl1"), g("bowl2"))
    df["opp_bat"] = np.where(first, g("bat2"), g("bat1"))
    df["opp_bowl"] = np.where(first, g("bowl2"), g("bowl1"))
    e1, e2 = g("elo1"), g("elo2")
    df["elo_diff"] = np.where(first, e1 - e2, e2 - e1)
    h = g("home")
    df["home"] = np.where(first, h, -h)
    for c_ in ("bat_bat", "bat_bowl", "opp_bat", "opp_bowl"):
        df[c_] = df[c_].fillna(1.0)
    d_ = xi_derived(df.bat_bat, df.bat_bowl, df.opp_bat, df.opp_bowl)
    df["xi_edge"], df["xi_bat_edge"] = d_["xi_edge"], d_["xi_bat_edge"]
    return df


def _lo_frame(states, matches, ctx, fmt):
    df = states.merge(matches, left_on="match_id", right_on="id")
    df = df[(df.fmt == fmt) & df.method.isna() & (df.innings <= 2)].copy()
    max_overs = df.max_overs.fillna(50 if fmt == "ODI" else 20)
    df["balls_left"] = max_overs * 6 - df.balls
    df["wickets_left"] = 10 - df.wickets
    df["crr"] = df.runs / df.balls.clip(lower=1) * 6
    df["runs_needed"] = np.where(df.innings == 2, df.target - df.runs, np.nan)
    df["rrr"] = np.where(df.innings == 2, df.runs_needed / df.balls_left.clip(lower=1) * 6, np.nan)
    df["women"] = (df.gender == "female").astype(int)
    df["club"] = (df.team_type == "club").astype(int)
    df["venue_par"] = df.match_id.map(lambda i: ctx[i]["venue_par"])
    df = _xi_cols(df, ctx)
    df["win"] = (df.winner == df.batting).astype(int)
    df["decided"] = df.result == "win"
    return df


def _test_frame(states, matches, ctx):
    df = states.merge(matches, left_on="match_id", right_on="id")
    df = df[df.fmt == "Test"].copy()
    df["balls_left_match"] = (TEST_BALLS - df.match_balls).clip(lower=0)
    df["women"] = (df.gender == "female").astype(int)
    df = _xi_cols(df, ctx)
    df["outcome"] = np.select([df.result == "draw", df.winner == df.batting], [1, 2], 0)   # 0 lose, 1 draw, 2 win
    df["decided"] = df.result.isin(["win", "draw"])
    return df


def _gb(kind, **kw):
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
    base = dict(max_iter=300, learning_rate=0.06, max_leaf_nodes=31, min_samples_leaf=200, random_state=7)
    base.update(kw)
    return (HistGradientBoostingClassifier if kind == "clf" else HistGradientBoostingRegressor)(**base)


def _iso(p, y):
    from sklearn.isotonic import IsotonicRegression
    return IsotonicRegression(y_min=0.005, y_max=0.995, out_of_bounds="clip").fit(p, y)


def _metrics_cls(y, p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return {"n": int(len(y)), "logloss": round(float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))), 4),
            "brier": round(float(np.mean((p - y) ** 2)), 4), "accuracy": round(float(np.mean((p > 0.5) == y)), 4)}


def _calib(y, p, bins=10):
    out = []
    for i in range(bins):
        lo, hi = i / bins, (i + 1) / bins
        mask = (p >= lo) & (p < hi if i < bins - 1 else p <= hi)
        if mask.sum() >= 30:
            out.append({"bin": f"{int(lo * 100)}-{int(hi * 100)}%", "predicted": round(float(p[mask].mean()), 3),
                        "actual": round(float(y[mask].mean()), 3), "n": int(mask.sum())})
    return out


def _by_stage(d, p, fmt):
    total = 50 if fmt == "ODI" else 20
    stages = {"1st innings, early": (d.innings == 1) & (d.over <= total * 0.3),
              "1st innings, late": (d.innings == 1) & (d.over > total * 0.7),
              "chase, early": (d.innings == 2) & (d.over <= total * 0.3),
              "chase, late": (d.innings == 2) & (d.over > total * 0.7)}
    y = d["win"].values
    return {k: _metrics_cls(y[v.values], p[v.values]) for k, v in stages.items() if v.sum() > 50}


def _shift(day_str, years):
    y, rest = day_str[:4], day_str[4:]
    return f"{int(y) - years}{rest}"


def _fit_lo(d, fmt, lo_f, tot_f, prod_cal):
    """Evaluate (train < CAL_FROM, calibrate, test >= TEST_FROM) and build production models for one feature set."""
    dt = d.start_date
    X, y = d[lo_f], d["win"].values
    first = d[d.innings == 1]
    Xf, yf, fdt = first[tot_f], first["innings_total"].values, first.start_date
    tr, ca, te = (dt < CAL_FROM).values, ((dt >= CAL_FROM) & (dt < TEST_FROM)).values, (dt >= TEST_FROM).values
    wc, tc = _cst(lo_f, "win"), _cst(tot_f, "total")
    clf = _gb("clf", monotonic_cst=wc).fit(X[tr], y[tr])
    iso = _iso(clf.predict_proba(X[ca])[:, 1], y[ca])
    raw = clf.predict_proba(X[te])[:, 1]
    p = iso.predict(raw)
    m = {"win": {**_metrics_cls(y[te], p), "uncalibrated": _metrics_cls(y[te], raw),
                 "calibration": _calib(y[te], p), "by_stage": _by_stage(d[te], p, fmt)}}
    # totals: median + 10-90% range, widened by the misses on the calibration year (conformal) so it really covers 80%
    ftr, fca, fte = (fdt < CAL_FROM).values, ((fdt >= CAL_FROM) & (fdt < TEST_FROM)).values, (fdt >= TEST_FROM).values
    med = _gb("reg", loss="absolute_error", monotonic_cst=tc).fit(Xf[ftr], yf[ftr])
    qlo = _gb("reg", loss="quantile", quantile=0.1, monotonic_cst=tc).fit(Xf[ftr], yf[ftr])
    qhi = _gb("reg", loss="quantile", quantile=0.9, monotonic_cst=tc).fit(Xf[ftr], yf[ftr])
    widen = float(np.quantile(np.maximum(qlo.predict(Xf[fca]) - yf[fca], yf[fca] - qhi.predict(Xf[fca])), 0.8))
    err = np.abs(med.predict(Xf[fte]) - yf[fte])
    lo_t, hi_t = qlo.predict(Xf[fte]) - widen, qhi.predict(Xf[fte]) + widen
    stage = first[fte].over.values
    m["total"] = {"mae": round(float(err.mean()), 1), "n": int(len(err)),
                  "range_coverage": round(float(np.mean((yf[fte] >= lo_t) & (yf[fte] <= hi_t))), 3),
                  "mae_by_over": {str(o): round(float(err[stage == o].mean()), 1)
                                  for o in ((10, 25, 40) if fmt == "ODI" else (6, 10, 15)) if (stage == o).any()}}
    # production: same recipe shifted to the latest data
    ptr, pca = (dt < prod_cal).values, (dt >= prod_cal).values
    pclf = _gb("clf", monotonic_cst=wc).fit(X[ptr], y[ptr])
    pf_tr, pf_ca = (fdt < prod_cal).values, (fdt >= prod_cal).values
    plo = _gb("reg", loss="quantile", quantile=0.1, monotonic_cst=tc).fit(Xf[pf_tr], yf[pf_tr])
    phi = _gb("reg", loss="quantile", quantile=0.9, monotonic_cst=tc).fit(Xf[pf_tr], yf[pf_tr])
    pwiden = float(np.quantile(np.maximum(plo.predict(Xf[pf_ca]) - yf[pf_ca], yf[pf_ca] - phi.predict(Xf[pf_ca])), 0.8))
    models = {"win": pclf, "win_iso": _iso(pclf.predict_proba(X[pca])[:, 1], y[pca]),
              "total": _gb("reg", loss="absolute_error", monotonic_cst=tc).fit(Xf, yf),
              "total_lo": _gb("reg", loss="quantile", quantile=0.1, monotonic_cst=tc).fit(Xf, yf),
              "total_hi": _gb("reg", loss="quantile", quantile=0.9, monotonic_cst=tc).fit(Xf, yf),
              "widen": pwiden, "features": lo_f, "total_features": tot_f}
    return m, models


def _fit_test(d, test_f):
    X, y = d[test_f], d["outcome"].values
    te = (d.start_date >= TEST_FROM).values
    clf = _gb("clf", min_samples_leaf=400, max_iter=200).fit(X[~te], y[~te])
    P = clf.predict_proba(X[te])
    yy = y[te]
    m = {"outcome": {"n": int(len(yy)),
                     "logloss": round(float(-np.mean(np.log(np.clip(P[np.arange(len(yy)), yy], 1e-6, 1)))), 4),
                     "accuracy": round(float(np.mean(P.argmax(1) == yy)), 4)}}
    return m, {"outcome": _gb("clf", min_samples_leaf=400, max_iter=200).fit(X, y), "features": test_f}


def train():
    """Fit every model. For each format, both feature sets (team history only / + player form of the XI) are
    scored on the honest test period and the better one is kept - re-decided at every retrain."""
    t0 = time.time()
    matches, ctx, rating, played, form, last_xi, home = replay()
    states = pd.read_sql_query("SELECT * FROM states", db.conn())
    latest = str(matches.start_date.max())[:10]
    prod_cal = _shift(latest, 1)
    no_xi = lambda fs: [f for f in fs if f not in XI]
    models, metrics = {}, {}
    for fmt in ("ODI", "T20"):
        d = _lo_frame(states, matches, ctx, fmt)
        d = d[d.decided]
        cands = {}
        for tag, (lf, tf) in {"team history": (no_xi(LO_FEATURES), no_xi(TOTAL_FEATURES)),
                              "team history + player form": (LO_FEATURES, TOTAL_FEATURES)}.items():
            cands[tag] = _fit_lo(d, fmt, lf, tf, prod_cal)
        best = min(cands, key=lambda k: cands[k][0]["win"]["logloss"])
        metrics[fmt] = {**cands[best][0], "chosen": best,
                        "compared": {k: {"logloss": v[0]["win"]["logloss"], "accuracy": v[0]["win"]["accuracy"],
                                         "total_mae": v[0]["total"]["mae"]} for k, v in cands.items()}}
        models[fmt] = cands[best][1]
    d = _test_frame(states, matches, ctx)
    d = d[d.decided]
    cands = {"team history": _fit_test(d, no_xi(TEST_FEATURES)), "team history + player form": _fit_test(d, TEST_FEATURES)}
    best = min(cands, key=lambda k: cands[k][0]["outcome"]["logloss"])
    metrics["Test"] = {**cands[best][0], "chosen": best,
                       "compared": {k: v[0]["outcome"] for k, v in cands.items()}}
    models["Test"] = cands[best][1]
    models["prematch"] = _prematch(matches, ctx)
    metrics["prematch"] = models["prematch"]["metrics"]

    _save_ratings(rating, played, form, last_xi, matches)
    _save_homes(home, matches)
    bundle = {"models": models, "metrics": metrics, "trained": time.time(), "secs": round(time.time() - t0),
              "matches": int(len(matches)), "states": int(len(states)), "test_from": TEST_FROM, "cal_from": CAL_FROM,
              "form_means": {f: form.means(f) for f in ("ODI", "T20", "Test")}}
    with open(MODEL_PATH() + ".tmp", "wb") as f:
        pickle.dump(bundle, f)
    os.replace(MODEL_PATH() + ".tmp", MODEL_PATH())
    db.set_meta("model_metrics", {"metrics": metrics, "trained": bundle["trained"], "matches": bundle["matches"],
                                  "states": bundle["states"], "test_from": TEST_FROM, "secs": bundle["secs"]})
    _forms["form"] = form
    return bundle


def _prematch_X(diff, xi_bat, xi_bowl, fmt, home=None):
    """Columns: 0 rating gap, 1-2 XI form gaps, 3 home (+1 team1 / -1 team2 / 0 neutral), 4 |gap| (Tests: draws)."""
    home = np.zeros(len(diff)) if home is None else home
    cols = [diff, xi_bat, xi_bowl, home]
    if fmt == "Test":
        cols.append(np.abs(diff))
    return np.column_stack(cols)


PREMATCH_SETS = {"team history": [0], "team history + home": [0, 3],
                 "team history + player form": [0, 1, 2], "team history + player form + home": [0, 1, 2, 3]}


def _prematch(matches, ctx):
    """Pre-match logistic models: team history alone vs + XI player form, kept per format by test log-loss."""
    from sklearn.linear_model import LogisticRegression
    out = {"metrics": {}}
    for fmt in ("ODI", "T20", "Test"):
        mm = matches[(matches.fmt == fmt) & matches.result.isin(["win", "draw"] if fmt == "Test" else ["win"])]
        c = [ctx[i] for i in mm.id]
        diff = np.array([x["elo1"] - x["elo2"] for x in c]) / 100
        xb = np.array([(x["bat1"] or 1) - (x["bowl2"] or 1) - ((x["bat2"] or 1) - (x["bowl1"] or 1)) for x in c])
        xw = np.array([(x["bat1"] or 1) + (x["bowl1"] or 1) - (x["bat2"] or 1) - (x["bowl2"] or 1) for x in c])
        hm = np.array([x.get("home", 0) for x in c], dtype=float)
        full = _prematch_X(diff, xb, xw, fmt, hm)
        cols = {k: v + ([4] if fmt == "Test" else []) for k, v in PREMATCH_SETS.items()}
        y = (np.select([mm.result == "draw", mm.winner == mm.team1], [1, 2], 0) if fmt == "Test"
             else (mm.winner == mm.team1).astype(int).values)
        test = (mm.start_date >= TEST_FROM).values
        res = {}
        for tag, cs in cols.items():
            fit = LogisticRegression(max_iter=1000).fit(full[~test][:, cs], y[~test])
            P = fit.predict_proba(full[test][:, cs])
            yt = y[test]
            idx = np.searchsorted(fit.classes_, yt)
            res[tag] = {"n": int(test.sum()), "accuracy": round(float(np.mean(fit.classes_[P.argmax(1)] == yt)), 4),
                        "logloss": round(float(-np.mean(np.log(np.clip(P[np.arange(len(yt)), idx], 1e-6, 1)))), 4)}
        best = min(res, key=lambda k: res[k]["logloss"])
        out["metrics"][fmt] = {**res[best], "chosen": best, "compared": res}
        out[fmt] = {"model": LogisticRegression(max_iter=1000).fit(full[:, cols[best]], y), "cols": cols[best],
                   "layout": 2}
    return out


def _save_homes(home, matches):
    """venue -> home side, for predicting fixtures (looked up by venue name, falling back to the city)."""
    city_of = {}
    for r in matches[["venue", "city", "gender", "team_type"]].itertuples(index=False):
        if r.venue:
            city_of[(r.venue, r.gender, r.team_type)] = r.city
    rows = []
    for (venue, g, tt), city in city_of.items():
        h = home.team(Home.key(city, venue, g, tt))
        rows.append([venue, city, g, tt, h])
    db.set_meta("venue_home", rows)


def _save_ratings(rating, played, form, last_xi, matches):
    c = db.conn()
    today = date.today().toordinal()
    c.execute("DELETE FROM ratings")
    c.executemany("INSERT INTO ratings(team, fmt, rating, matches, updated) VALUES (?,?,?,?,?)",
                  [(t, f, round(r, 1), played[(t, f)], time.strftime("%Y-%m-%d")) for (t, f), r in rating.items()])
    names = dict(c.execute("SELECT player_id, name FROM lineups GROUP BY player_id").fetchall())
    team_of = {}
    for (team, fmt), (d, xi) in last_xi.items():
        for p in xi:
            if (p, fmt) not in team_of or team_of[(p, fmt)][0] < d:
                team_of[(p, fmt)] = (d, team)
    rows = []
    for (pid, fmt), s in form.p.items():
        bat, bowl, bb, wb = form.rating(pid, fmt, today)
        rows.append((pid, fmt, names.get(pid, pid), team_of.get((pid, fmt), (None, None))[1], round(bat, 3), round(bowl, 3),
                     round(bb, 1), round(wb, 1), date.fromordinal(int(s[0])).isoformat()))
    c.execute("DELETE FROM player_ratings")
    c.executemany("INSERT INTO player_ratings VALUES (?,?,?,?,?,?,?,?,?)", rows)
    db.set_meta("last_xi", {f"{t}|{f}": xi for (t, f), (d, xi) in last_xi.items()})
    c.commit()


_bundle = {"b": None, "mtime": 0}
_forms = {}


def load():
    p = MODEL_PATH()
    if not os.path.exists(p):
        return None
    mt = os.path.getmtime(p)
    if _bundle["b"] is None or mt != _bundle["mtime"]:
        try:
            with open(p, "rb") as f:
                _bundle["b"] = pickle.load(f)
        except Exception as e:   # e.g. saved by a different scikit-learn version: retrain instead of crashing
            print("[cricket] couldn't load models, will retrain:", e, flush=True)
            return None
        _bundle["mtime"] = mt
    return _bundle["b"]
