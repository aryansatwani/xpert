"""ESPN (unofficial API): Premier League clubs' fixtures in other competitions (Europe + domestic cups)."""
from datetime import datetime, timedelta, timezone

from . import data
from .names import match_team

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
COMPS = {
    "uefa.champions": "UCL", "uefa.europa": "UEL", "uefa.europa.conf": "UECL",
    "eng.fa": "FA Cup", "eng.league_cup": "EFL Cup",
}


def _months(start, end):
    d = datetime(start.year, start.month, 1, tzinfo=start.tzinfo)
    while d <= end:
        yield d.strftime("%Y%m")
        d = (d + timedelta(days=32)).replace(day=1)


def schedule(boot, start, end):
    """{fpl_team_id: [{"date": datetime, "comp": "UCL", "opp": str}]} for non-PL fixtures in [start, end].
    Returns ({}, error) if ESPN is unreachable."""
    try:
        teams = data._get(f"{BASE}/eng.1/teams", "espn/pl_teams", 24 * data.HOUR)
        espn_teams = {t["team"]["id"]: [t["team"]["displayName"], t["team"].get("shortDisplayName", ""),
                                        t["team"].get("abbreviation", "")]
                      for t in teams["sports"][0]["leagues"][0]["teams"]}
    except Exception as e:
        return {}, str(e)
    to_fpl = {}
    for t in boot["teams"]:
        eid = match_team(t, espn_teams)
        if eid:
            to_fpl[eid] = t["id"]

    out = {tid: [] for tid in to_fpl.values()}
    errors = []
    for comp, label in COMPS.items():
        for ym in _months(start, end):
            try:
                sb = data._get(f"{BASE}/{comp}/scoreboard?dates={ym}", f"espn/{comp}_{ym}", 6 * data.HOUR)
            except Exception as e:
                errors.append(f"{comp} {ym}: {e}")
                continue
            for ev in sb.get("events", []):
                when = datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
                if not (start <= when <= end):
                    continue
                comps = ev["competitions"][0]["competitors"]
                for c in comps:
                    tid = to_fpl.get(c["team"]["id"])
                    if tid:
                        opp = next((o["team"]["displayName"] for o in comps if o is not c), "")
                        out[tid].append({"date": when, "comp": label, "opp": opp, "home": c.get("homeAway") == "home"})
    return out, ("; ".join(errors[:3]) if errors else None)


def now():
    return datetime.now(timezone.utc)
