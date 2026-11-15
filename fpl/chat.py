"""Ask XPERT: answers common FPL questions straight from XPERT's own model. No AI, no API calls, nothing billed.

Understands: captain picks, X vs Y, cheaper look-alikes, my transfers, team fixtures, best players under a price,
a player's outlook, chip strategy (the Chips tab's simulation), a player's past seasons, past-season leaderboards
(FPL archive from 2016/17) and the user's own FPL history. Anything else gets a list of what it can answer;
off-topic questions get a fixed out-of-scope reply.
"""
import re

def chip_summary(ctx):
    """Compact view of the Chips tab's plan, for the assistant and the free answers."""
    c = ctx["chips"]()
    if not c:
        return {"error": "Set your Team ID at the top of the page first."}
    if c.get("error"):
        return c
    s = c.get("strategy") or {}
    by = {p["id"]: p["name"] for p in ctx["model"]()["players"]}
    return {
        "chips_available": c["available"], "window_ends_gw": c["window_end"],
        "later_chip_sets": c.get("future_sets"),
        "best_plan": s["plans"][0]["summary"] if s.get("plans") else None,
        "plans": [{"summary": p["summary"], "gain_vs_no_chips": p["gain_vs_no_chips"], "chips": p["chips"]}
                  for p in s.get("plans", [])],
        "each_chip_alone": [{"chip": r["name"], "best_gw": r["best_gw"], "gain": r["gain"], "advice": r["advice"]}
                            for r in c["recommendations"]],
        "gameweeks": [{"gw": w["gw"], "teams_with_doubles": w["dgw_teams"], "teams_blanking": w["bgw_teams"],
                       "tc_pick": by.get(w["tc"]["player"]), "tc_xp": w["tc"]["gain"], "bench_xp": w["bb"]["gain"],
                       "free_hit_gain": w["fh"]["gain"]} for w in c["weeks"]],
    }


# ------------------------------------------------------------------ free answers (no API call)
POS_WORDS = {"gk": "GKP", "gkp": "GKP", "keeper": "GKP", "keepers": "GKP", "goalkeeper": "GKP", "goalkeepers": "GKP",
             "def": "DEF", "defs": "DEF", "defender": "DEF", "defenders": "DEF",
             "mid": "MID", "mids": "MID", "midfielder": "MID", "midfielders": "MID",
             "fwd": "FWD", "fwds": "FWD", "forward": "FWD", "forwards": "FWD", "striker": "FWD", "strikers": "FWD"}
HELP = ("I can answer these instantly: **who should I captain**, **X vs Y**, **cheaper alternative to X**, "
        "**my transfers**, **ARS fixtures**, **best mids under 7m**, **how is X looking**, **when should I use my chips**, "
        "**X's past seasons**, **top defenders 2024/25**, **my past seasons**, or **Arsenal v Chelsea prediction**.")


OUT_OF_SCOPE = "Sorry, I can't answer that; it's outside my scope. Ask me about FPL or football."
TOPIC_WORDS = r"""fpl fantasy football soccer premier league epl pl ucl champions europa cup player players captain captaincy
 vice armband transfer transfers sell buy hit hits wildcard wc free hit freehit fh bench boost bb triple tc chip chips
 gameweek gameweeks gw dgw bgw double blank fixture fixtures fdr points xp xg xa xgi npxg goal goals assist assists clean
 sheet sheets cs bonus bps defcon tackles injury injured injuries doubt suspended suspension price prices rise fall
 owned ownership eo template differential differentials league mini rank team squad xi lineup line-up starting minutes
 rotation manager coach striker forward forwards midfielder midfielders mid mids defender defenders def keeper keepers
 goalkeeper gk gkp budget value form fixture rival rivals season seasons past history career haul hauls penalty
 penalties pens set piece win wins won lose draw odds score scores prediction predict predictions title relegation""".split()


def on_topic(q, model):
    """Cheap check that a question is about football/FPL before any paid call: topic words, a team, or a player."""
    words = set(re.findall(r"[a-z0-9-]+", q))
    if words & set(TOPIC_WORDS):
        return True
    return _team_in(q, model) is not None


def _norm(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


def _players_in(text, model):
    """Players named in a question, in the order they appear (longest name wins on overlaps)."""
    t = " " + re.sub(r"[^a-z0-9' -]", " ", _norm(text)) + " "
    hits = []
    for p in model["players"]:
        web = _norm(p["name"])
        names = {web, web.split(".")[-1], _norm(p["full_name"].split(" ")[-1])}
        first = _norm(p["full_name"].split(" ")[0])
        if "." in web and first[:1] == web[:1]:  # "B.Fernandes" is also "Bruno"
            names.add(first)
        for nm in names:
            nm = nm.strip(". ")
            if len(nm) < 3:
                continue
            i = t.find(" " + nm + " ")
            if i >= 0:
                hits.append((i, -len(nm), -p["minutes"], p["id"]))
    hits.sort()
    out, taken = [], []
    by = {p["id"]: p for p in model["players"]}
    for i, neg_len, _, pid in hits:
        span = (i, i - neg_len)
        if any(a <= span[0] < b for a, b in taken) or pid in [o["id"] for o in out]:
            continue
        taken.append(span)
        out.append(by[pid])
    return out


def _team_in(text, model):
    t = _norm(text)
    for tid, tm in model["teams"].items():
        if re.search(r"\b" + tm["short"].lower() + r"\b", t) or _norm(tm["name"]) in t:
            return tid
    return None


def _fmt_player(p, gws):
    fx = ", ".join(f"{f['opp']} ({'H' if f['home'] else 'A'})" for f in p["fixtures"][0]) if p["fixtures"] else "blank"
    return (f"**{p['name']}** ({p['team_short']} {p['pos']}, £{p['price']:.1f}m, {p['own']:.0f}% owned): "
            f"{p['xp_next']:.1f} xP in GW{gws[0]} vs {fx}, {p['xp_total']:.1f} xP over the next {len(gws)}")


def quick_answer(question, ctx):
    """Answer common question shapes from the model directly. Returns markdown text, or None to hand over to Claude."""
    q = _norm(question).strip()
    model = ctx["model"]()
    gws = model["gws"]
    if not gws:
        return None
    named = _players_in(question, model)
    mine = bool(re.search(r"\b(my|i|me)\b", q))

    if re.fullmatch(r"(help|hi|hello|hey|what can you do\??)", q):
        return "Hi! " + HELP
    if not named and not on_topic(q, model):
        return OUT_OF_SCOPE

    # chip strategy
    chip_words = re.search(r"\b(chips?|wildcard|wc|free ?hit|fh|bench ?boost|bb|triple ?captain|tc)\b", q)
    if chip_words and not named:
        if re.search(r"\b(used|played|history)\b", q) and re.search(r"\b(i|my|me)\b", q) and not re.search(r"\b(should|when|best)\b", q):
            h = ctx["my_history"]()
            if h:
                used = h["this_season"]["chips_used"]
                return ("Chips you've played this season: " + ", ".join(f"{c['chip']} (GW{c['gw']})" for c in used) + "."
                        if used else "You haven't played a chip yet this season.")
        s = chip_summary(ctx)
        if s.get("error"):
            return s["error"]
        if not s["plans"]:
            return f"No chips left in this window (ends GW{s['window_ends_gw']})." + (
                f" Your next set unlocks GW{s['later_chip_sets'][0]['start']}." if s.get("later_chip_sets") else "")
        best = s["plans"][0]
        alts = "\n".join(f"- {p['summary']} ({p['gain_vs_no_chips']:+.1f} xP)" for p in s["plans"][1:3])
        dgw = [f"GW{w['gw']}" for w in s["gameweeks"] if w["teams_with_doubles"]]
        bgw = [f"GW{w['gw']}" for w in s["gameweeks"] if w["teams_blanking"]]
        return (f"**XPERT's chip plan** (window ends GW{s['window_ends_gw']}, you hold {', '.join(s['chips_available'])}):\n\n"
                f"**{best['summary']}** → {best['gain_vs_no_chips']:+.1f} xP vs playing none.\n\nAlternatives:\n{alts}\n\n"
                + (f"Doubles in range: {', '.join(dgw)}. " if dgw else "No double gameweeks confirmed in range yet. ")
                + (f"Blanks: {', '.join(bgw)}." if bgw else "")
                + "\n\nFull week-by-week plan in the Chips tab; it changes as fixtures and injuries do.")

    # past seasons: a player's career
    from .history import parse_season, season_label
    past = re.search(r"\b(last season|previous season|past seasons?|seasons? ago|history|career|20\d\d|\d\d/\d\d)\b", q)
    if past and len(named) == 1:
        h = ctx["player_history"](named[0]["id"])
        if h.get("error"):
            return h["error"]
        rows = "\n".join(f"| {s['season']} | {s['points']} | {s['minutes']} | {s['goals']} | {s['assists']} | {s['clean_sheets']} | £{s['price_start']:.1f}→£{s['price_end']:.1f} |"
                         for s in h["past_seasons"][-6:])
        if not rows:
            return f"{h['name']} has no previous FPL seasons; this is their first."
        t = h["this_season"]
        return (f"**{h['name']}** ({h['team']} {h['pos']}) in FPL:\n\n| Season | Pts | Mins | G | A | CS | Price |\n|---|---|---|---|---|---|---|\n{rows}\n\n"
                f"This season so far: {t['points']} pts, {t['goals']}G {t['assists']}A in {t['minutes']} mins.")

    # past seasons: a player who has since left the Premier League (only in the archive)
    if past and not named:
        season = parse_season(q, model["season"])
        if season is not None and season < model["season"]:
            hit = ctx["archive_player"](season, q)
            if hit:
                return (f"**{hit['name']}** ({hit['team']}, {hit['pos']}) in {hit['season']}: **{hit['points']} pts**, "
                        f"{hit['goals']}G {hit['assists']}A, {hit['clean_sheets']} CS, {hit['bonus']} bonus in {hit['minutes']} mins "
                        f"(£{hit['price_start']:.1f}m → £{hit['price_end']:.1f}m). They're not in this season's game.")

    # past seasons: leaderboards
    if past and not named and re.search(r"\b(best|top|most|highest|leaders?|who)\b", q):
        season = parse_season(q, model["season"])
        if season is not None and season < model["season"]:
            pos = next((POS_WORDS[w] for w in re.findall(r"[a-z]+", q) if w in POS_WORDS), None)
            sort = ("goals" if "goal" in q else "assists" if "assist" in q else "clean_sheets" if "clean" in q
                    else "bonus" if "bonus" in q else "value" if re.search(r"\b(value|budget|cheap)", q) else "points")
            r = ctx["leaders"](season, pos, sort, 10, None)
            if r.get("error"):
                return r["error"]
            lines = "\n".join(f"{i + 1}. **{p['name']}** ({p['team']}, {p['pos']}, £{p['price_start']:.1f}m): {p['points']} pts · {p['goals']}G {p['assists']}A · {p['clean_sheets']} CS"
                              for i, p in enumerate(r["players"]))
            return f"Top {pos + 's' if pos else 'players'} of {r['season']} by {sort.replace('_', ' ')}:\n\n{lines}"

    # my own history
    if mine and re.search(r"\b(past seasons?|previous seasons?|history|best rank|my rank|how have i done|how did i do|last season|my seasons?)\b", q):
        h = ctx["my_history"]()
        if not h:
            return "Set your Team ID at the top of the page first."
        rows = "\n".join(f"| {p['season']} | {p['points']} | {p['rank']:,} |" for p in h["past_seasons"][-8:])
        t = h["this_season"]
        best_rank = min(h["past_seasons"], key=lambda p: p["rank"], default=None)
        return ((f"| Season | Points | Overall rank |\n|---|---|---|\n{rows}\n\n" if rows else "") +
                (f"Best finish: **{best_rank['rank']:,}** in {best_rank['season']}. " if best_rank else "") +
                f"This season: {t['points']} pts, rank {t['overall_rank']:,}" +
                (f"; best week GW{t['best_gw']['gw']} ({t['best_gw']['points']})" if t["best_gw"] else "") +
                f"; {t['hits_taken']} pts spent on hits and {t['bench_points']} left on the bench.")

    # match predictions and odds
    tid = _team_in(question, model)
    if tid is not None and re.search(r"\b(predict\w*|odds|win|beat|score|result|chances?|probability|draw|lose)\b", q):
        P = ctx["predictions"]()
        others = [t for t, tm in model["teams"].items() if t != tid and
                  (re.search(r"\b" + tm["short"].lower() + r"\b", q) or _norm(tm["name"]) in q)]
        short = model["teams"][tid]["short"]
        ms = [m for m in P["matches"] if short in (m["home"], m["away"])]
        if others:
            o = model["teams"][others[0]]["short"]
            ms = [m for m in ms if o in (m["home"], m["away"])] or ms
        if not ms:
            return f"No upcoming {model['teams'][tid]['name']} match in the next {len(gws)} gameweeks."
        m = ms[0]
        pc = lambda d: f"{round(100 * d['h'])}% / {round(100 * d['d'])}% / {round(100 * d['a'])}%"
        rec = ctx["prediction_record"]()["overall"]
        return (f"**GW{m['gw']}: {m['home_name']} v {m['away_name']}**\n\n"
                f"Predicted score **{m['score']}** (xG {m['xg_home']:.2f}–{m['xg_away']:.2f}); other likely scores "
                + ", ".join(f"{s['score']} ({round(100 * s['p'])}%)" for s in m["top_scores"][1:]) + ".\n\n"
                f"| | Home | Draw | Away |\n|---|---|---|---|\n| XPERT | {pc(m['xpert']).replace(' / ', ' | ')} |\n"
                + (f"| Market ({m['market'].get('provider') or 'bookmaker'}) | {pc(m['market']).replace(' / ', ' | ')} |\n" if m["market"] else "")
                + f"\nOver 2.5 goals {round(100 * m['over25'])}%, both teams score {round(100 * m['btts'])}%."
                + (f"\n\nTrack record: XPERT called {round(100 * rec['xpert']['accuracy'])}% of {rec['matches']} results so far"
                   + (f" (market {round(100 * rec['market']['accuracy'])}%)" if rec.get("market") else "") + "." if rec and rec.get("xpert") else "")
                + "\n\nAll fixtures in Fixtures → Match predictions.")

    # captaincy
    if "captain" in q and not named:
        t = ctx["team"]() if mine else None
        if t:
            xi = sorted([s for s in t["squad"] if s["slot"] <= 11], key=lambda s: -s["xp_next"])[:3]
            lines = [f"{i + 1}. {_fmt_player(s, gws)}" for i, s in enumerate(xi)]
            gap = xi[0]["xp_next"] - xi[1]["xp_next"] if len(xi) > 1 else 0
            note = "Close call; go with your gut or the lower-owned one." if gap < 0.5 else f"{xi[0]['name']} is {gap:.1f} xP clear."
            return f"Captain picks from your XI for GW{gws[0]}:\n\n" + "\n".join(lines) + f"\n\n{note}"
        top = sorted([p for p in model["players"] if p["status"] != "u"], key=lambda p: -p["xp_next"])[:5]
        return f"Top captain options for GW{gws[0]}:\n\n" + "\n".join(f"{i + 1}. {_fmt_player(p, gws)}" for i, p in enumerate(top))

    # X vs Y where one name isn't a current FPL player
    vs = re.search(r"\b(vs|versus|or|compare)\b", q)
    if vs and len(named) == 1:
        return (f"I found {named[0]['name']} but not the other player; they may not be in FPL this season "
                f"or go by a different name. Try their FPL name (e.g. as it appears in the Players tab).")

    # X vs Y
    if len(named) >= 2 and re.search(r"\b(vs|versus|or|compare|better)\b", q):
        ps = named[:4]
        rows = "\n".join(f"| {p['name']} | £{p['price']:.1f}m | {p['xp_next']:.1f} | {p['xp_total']:.1f} | {p['form']:.1f} | {round(100 * (p.get('p_start') or 0))}% |" for p in ps)
        best = max(ps, key=lambda p: p["xp_total"])
        second = sorted(ps, key=lambda p: -p["xp_total"])[1]
        gap = best["xp_total"] - second["xp_total"]
        verdict = f"**{best['name']}** projects {gap:.1f} xP more over the next {len(gws)} GWs." if gap >= 1 else \
            f"Very close ({gap:.1f} xP apart over {len(gws)} GWs); price and fixtures should decide."
        return (f"| Player | Price | GW{gws[0]} xP | Next {len(gws)} xP | Form | Start chance |\n|---|---|---|---|---|---|\n{rows}\n\n{verdict}")

    # cheaper / similar
    if named and re.search(r"\b(cheaper|similar|like|alternative|replacement|budget)\b", q):
        p = named[0]
        m = re.search(r"(?:under|below|<)\s*£?(\d+(?:\.\d)?)", q)
        cap = float(m.group(1)) if m else p["price"] - 0.1
        r = ctx["similar"](p["id"], True, cap)
        if r.get("error"):
            return r["error"]
        top = sorted(r["similar"][:10], key=lambda x: -(x["similarity"] / 100 * x["xp_total"]))[:5]
        if not top:
            return f"No {p['pos']} under £{cap:.1f}m plays much like {p['name']}."
        lines = "\n".join(f"{i + 1}. **{x['name']}** ({x['team']}, £{x['price']:.1f}m): {x['similarity']:.0f}% similar"
                          f"{' · ' + ', '.join(x['style']) if x['style'] else ''} · {x['xp_total']:.1f} xP next {len(gws)}"
                          for i, x in enumerate(top))
        return f"Players under £{cap:.1f}m who play most like {p['name']} ({', '.join(r['target']['style']) or 'balanced'}):\n\n{lines}\n\nFull comparison in the Similar tab."

    # my transfers
    if mine and re.search(r"\b(transfer|transfers|sell|buy|bring in|move|moves|hit)\b", q) and not named:
        t = ctx["team"]()
        if not t:
            return "Set your Team ID at the top of the page first."
        by = {p["id"]: p for p in model["players"]}
        lines = []
        for s in t["scenarios"][1:4]:
            mv = ", ".join(f"{by[pr['out']]['name']} → {by[pr['in']]['name']}" for pr in s["pairs"])
            lines.append(f"- **{s['max_transfers']} transfer{'s' if s['max_transfers'] > 1 else ''}**"
                         f"{' (−' + str(s['hits'] * 4) + ')' if s['hits'] else ''}: {mv} → {s['gain']:+.1f} xP")
        sells = [s["name"] for s in t["squad"] if s.get("verdict") == "SELL"]
        return (f"**{t['advice']}** ({t['free_transfers']} FT, £{t['bank']:.1f}m in the bank)\n\n" + "\n".join(lines) +
                (f"\n\nFlagged to sell: {', '.join(sells)}." if sells else ""))

    # fixtures
    tid = _team_in(question, model)
    if tid is not None and re.search(r"\b(fixture|fixtures|run|schedule|games)\b", q):
        fx = model["fixtures"][tid]
        rows = []
        for g in gws:
            ms = fx[g]
            rows.append(f"- GW{g}: " + (", ".join(f"{model['teams'][f['opp']]['short']} ({'H' if f['home'] else 'A'}) "
                                                  f"att {f['fdr_att']}/5 · def {f['fdr_def']}/5" for f in ms) or "BLANK"))
        return f"**{model['teams'][tid]['name']}** next {len(gws)} GWs (1 = easy, 5 = hard):\n" + "\n".join(rows)

    # best <position> under <price>
    pos = next((POS_WORDS[w] for w in re.findall(r"[a-z]+", q) if w in POS_WORDS), None)
    if pos and re.search(r"\b(best|top|good|who)\b", q) and not named:
        m = re.search(r"(?:under|below|<|for)\s*£?(\d+(?:\.\d)?)", q)
        cap = float(m.group(1)) if m else None
        ps = [p for p in model["players"] if p["pos"] == pos and p["status"] != "u" and (cap is None or p["price"] <= cap)]
        key = "xp_next" if re.search(r"\b(this week|next week|gw)\b", q) else "xp_total"
        top = sorted(ps, key=lambda p: -p[key])[:6]
        return (f"Best {pos}s{f' under £{cap:.1f}m' if cap else ''} by {'next GW' if key == 'xp_next' else f'next {len(gws)} GWs'}:\n\n" +
                "\n".join(f"{i + 1}. {_fmt_player(p, gws)}" for i, p in enumerate(top)))

    # a single player's outlook
    if len(named) == 1 and len(q.split()) <= 8:
        p = named[0]
        flags = []
        if p.get("news"):
            flags.append(p["news"])
        if p.get("injury_risk") in ("Elevated", "High"):
            flags.append(f"injury risk {p['injury_risk']}")
        by_gw = " · ".join(f"GW{g} {x:.1f}" for g, x in zip(gws, p["xp"]))
        return (_fmt_player(p, gws) + f".\n\nBy gameweek: {by_gw}. Start chance {round(100 * (p.get('p_start') or 0))}%, "
                f"form {p['form']:.1f}, {p['goals']}G {p['assists']}A from {p['xg']:.1f} xG / {p['xa']:.1f} xA." +
                (f"\n\n⚠ {'; '.join(flags)}" if flags else ""))
    return None
