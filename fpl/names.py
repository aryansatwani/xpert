"""Name normalisation + fuzzy matching shared by the Understat / FotMob / ESPN integrations."""
import difflib
import unicodedata

TEAM_ALIASES = {
    "Man City": ["Manchester City"], "Man Utd": ["Manchester United", "Man United"],
    "Newcastle": ["Newcastle United"], "Nott'm Forest": ["Nottingham Forest", "Nottm Forest"],
    "Spurs": ["Tottenham", "Tottenham Hotspur"], "Wolves": ["Wolverhampton Wanderers", "Wolverhampton"],
    "Bournemouth": ["AFC Bournemouth"], "Brighton": ["Brighton & Hove Albion", "Brighton and Hove Albion"],
    "West Ham": ["West Ham United"], "Leeds": ["Leeds United"], "Sheffield Utd": ["Sheffield United"],
    "Ipswich": ["Ipswich Town"], "Leicester": ["Leicester City"], "Hull": ["Hull City"], "Coventry": ["Coventry City"],
    # UEFA's short club names (UCL Fantasy)
    "Atleti": ["Atlético Madrid", "Atletico Madrid"], "PSV": ["PSV Eindhoven"], "Shakhtar": ["Shakhtar Donetsk"],
    "Paris": ["Paris Saint-Germain"], "B. Dortmund": ["Borussia Dortmund"], "Leverkusen": ["Bayer Leverkusen"],
    "Sporting": ["Sporting CP"], "Benfica": ["SL Benfica"], "Salzburg": ["Red Bull Salzburg"], "Celtic": ["Celtic FC"],
    "Bayern München": ["Bayern Munich"], "Inter": ["Inter Milan"], "Leipzig": ["RB Leipzig"], "Stuttgart": ["VfB Stuttgart"],
    "S. Bratislava": ["Slovan Bratislava"], "Slavia Praha": ["Slavia Prague"],
}


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().replace("-", " ").replace("'", "").replace(".", " ").split())


def match_team(fpl_team, candidates):
    """fpl_team: FPL team dict; candidates: {key: [names...]}. Returns best key or None."""
    wants = [fpl_team["name"], *TEAM_ALIASES.get(fpl_team["name"], [])]
    wants = {norm(w) for w in wants}
    short = fpl_team["short_name"].lower()
    best, best_score = None, 0.0
    for key, names in candidates.items():
        for n in names:
            nn = norm(n)
            if not nn:
                continue
            if nn in wants or nn == short:
                return key
            score = max(difflib.SequenceMatcher(None, nn, w).ratio() for w in wants)
            if score > best_score:
                best, best_score = key, score
    return best if best_score >= 0.72 else None


def player_score(el, name):
    """Similarity between an FPL element and an external player name (0..1)."""
    n = norm(name)
    full = norm(f'{el["first_name"]} {el["second_name"]}')
    web = norm(el["web_name"])
    toks = n.split()
    s = max(difflib.SequenceMatcher(None, full, n).ratio(), difflib.SequenceMatcher(None, web, n).ratio())
    if web and (web == n or (len(web) > 3 and web in toks) or n.endswith(" " + web)):
        s = max(s, 0.9)
    if toks and toks[-1] in full.split() and toks[0][:1] == full[:1]:
        s = max(s, 0.85)
    return s
