<div align="center">

# XPERT

**Fantasy sports, by the numbers.**
A personal recommendation engine for **Fantasy Premier League**, **UCL Fantasy** and **F1 Fantasy**.

[![Live](https://img.shields.io/badge/live-xpert--fantasy.duckdns.org-22d3ee?style=flat-square)](https://xpert-fantasy.duckdns.org)
![Python](https://img.shields.io/badge/python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/flask-000000?style=flat-square&logo=flask)
![HiGHS](https://img.shields.io/badge/optimiser-HiGHS%20MILP-a78bfa?style=flat-square)
![Docker](https://img.shields.io/badge/docker-ready-2496ED?style=flat-square&logo=docker&logoColor=white)

<img src="docs/screenshots/fpl-my-team.png" alt="XPERT My Team view" width="900">

</div>

XPERT takes underlying stats from every competition a player appears in and turns them into **expected points per gameweek**. A mixed-integer optimiser then picks the transfers, XI, captain and chip timing that maximise expected points over the next few weeks. It runs on four free data sources, is self-hosted on an Oracle Cloud VM, and is shared with a small invite-only group of friends.

---

## Contents

- [How it's performing for me right now](#how-its-performing-for-me-right-now)
- [Screenshots](#screenshots)
- [What's inside](#whats-inside)
- [Architecture](#architecture)
- [How the FPL model works](#how-the-fpl-model-works)
- [Run it](#run-it)
- [Accounts](#accounts)
- [Hosting](#hosting)
- [Data freshness](#data-freshness)

---

## How it's performing for me right now

These are my real numbers for the **2026/27** season (team *I Baleba Can Fly*), pulled from the public FPL API on **1 Nov 2026**, during GW9. I started following XPERT's plan in **GW6**, when it recommended a 5-transfer rebuild and I made those exact 5 moves.

<p align="center"><img src="docs/season-2026-27.svg" alt="Points per gameweek versus the global average" width="760"></p>

| | GW1–5 (before XPERT) | GW6–9 (following XPERT) |
|---|---:|---:|
| My points | **338** | **189** |
| Global average | 299 | 193 |
| Difference | **+39** | **−4** |
| Gameweeks above average | 4 of 5 | 1 of 4 |
| Overall rank at the end of the window | 1,327,346 | 2,796,405 (GW9 live) |

**The GW6 rebuild, judged on points scored since:**

| Out | Pts | In | Pts | Net |
|---|---:|---|---:|---:|
| Kinsky | 20 | Trafford | 16 | −4 |
| Van Dijk | 14 | Gabriel | 28 | **+14** |
| Szoboszlai | 1 | Saka | 5 | +4 |
| João Pedro | 14 | Gonzalo | 8 | −6 |
| Havertz | 13 | Emersonn | 7 | −6 |
| **Total** | **62** | | **64** | **+2** |

**Verdict so far:** it hasn't paid off yet. The rebuild is +2 points over four gameweeks (Gabriel is carrying it), and the team has scored slightly below the average since GW6. GW8 was the best week (+14 over the average, a 1.47M GW rank). For reference, the GW6 model projected the recommended XI at **57.3 xP**. The XI actually scored 50. Four gameweeks is a small sample in a high-variance game, so the **Track record** tab keeps scoring every projection against what really happened, and its calibration step shrinks future projections towards the errors it measures (see step 11 below).

For context, my finishes before XPERT existed:

| Season | Points | Overall rank | Top % |
|---|---:|---:|---:|
| 2021/22 | 2,306 | 631,026 | 7% |
| 2022/23 | 2,313 | 1,392,854 | 12% |
| 2023/24 | 2,304 | 1,005,477 | 9% |
| 2024/25 | 2,373 | 778,244 | 7% |
| 2025/26 | 2,183 | 1,092,883 | 8% |

The aim is a consistent top 5% finish. I'll keep this section updated through the season.

---

## Screenshots

### Fantasy Premier League

| My Team | Transfers |
|---|---|
| <img src="docs/screenshots/fpl-my-team.png" width="440"> | <img src="docs/screenshots/fpl-transfers.png" width="440"> |
| **Planner** (10 GWs, PlanFPL-style) | **Chips** (every chip simulated in every GW) |
| <img src="docs/screenshots/fpl-planner.png" width="440"> | <img src="docs/screenshots/fpl-chips.png" width="440"> |
| **Insights** (charts with auto-written takeaways) | **Managers** (tactical profiles) |
| <img src="docs/screenshots/fpl-insights.png" width="440"> | <img src="docs/screenshots/fpl-managers.png" width="440"> |
| **Best XI** | **Track record** |
| <img src="docs/screenshots/fpl-bestxi.png" width="440"> | <img src="docs/screenshots/fpl-track.png" width="440"> |
| **Live** (auto-subs, provisional bonus, DefCon) | **Fixtures** (difficulty from xG, not reputation) |
| <img src="docs/screenshots/fpl-live.png" width="440"> | <img src="docs/screenshots/fpl-fixtures.png" width="440"> |

### UCL Fantasy and F1 Fantasy

| UCL Fantasy · Live | F1 · Race hub |
|---|---|
| <img src="docs/screenshots/ucl-home.png" width="440"> | <img src="docs/screenshots/f1-home.png" width="440"> |
| **F1 · My team** | **F1 · Drivers & teams** (4,000 simulations per race weekend) |
| <img src="docs/screenshots/f1-my-team.png" width="440"> | <img src="docs/screenshots/f1-drivers-teams.png" width="440"> |

---

## What's inside

| | FPL | UCL Fantasy | F1 Fantasy |
|---|:-:|:-:|:-:|
| Expected-points model | ✅ | ✅ | ✅ (Monte Carlo, 4,000 sims per weekend) |
| Transfer optimiser (MILP) | ✅ | ✅ | ✅ |
| Chip simulator | ✅ | ✅ | ✅ |
| Best XI / best teams | ✅ | ✅ | ✅ |
| Live points | ✅ | ✅ | — |
| Mini-leagues and top-10k / elite tracking | ✅ | ✅ | — |
| Insights, manager profiles, team news | ✅ | ✅ | circuits and grid simulator |
| Track record (projections vs actual) | ✅ | ✅ | ✅ |

**By the numbers:** ~9,300 lines of Python, JS and CSS, 4 data sources, 3 games, 15 FPL tabs, and a cache of ~265 MB of match logs and histories that rebuilds itself.

---

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        A[Official FPL API]
        B[Understat]
        C[FotMob]
        D[ESPN]
        E[F1 Fantasy feeds + Jolpica/Ergast]
    end
    Sources --> F[(Disk cache<br/>staleness-based refresh)]
    F --> G[Team ratings<br/>npxG + goals, shrunk to prior]
    F --> H[Player rates<br/>xG/90, xA/90, saves, DefCon, bonus]
    F --> I[Minutes model<br/>all-competition starts, role, injuries]
    I --> J[Fatigue + injury risk<br/>ACWR, rest days]
    G & H & J --> K[Expected points<br/>per player per fixture]
    K --> L[HiGHS MILP optimiser<br/>squad · XI · captain · hits]
    K --> M[Chip simulator]
    K --> N[Track record<br/>snapshot → evaluate → calibrate]
    N -. shrink factor .-> K
    L & M --> O[Flask API]
    O --> P[Vanilla JS UI]
```

**Stack:** Python, Flask, waitress, pandas and NumPy, HiGHS (`highspy`) for the MILP, vanilla JS and SVG charts, Docker, and Caddy for automatic HTTPS on an Oracle Cloud Always Free VM.

---

## How the FPL model works

### Data sources (all free)

| Source | Used for |
|---|---|
| Official FPL API | players, prices, xG/xA/xGI/xGC, defensive contributions, saves, bonus, minutes, injury flags, fixtures, your squad, transfers, mini-leagues, live scoring rules |
| Understat (`getLeagueData`) | team xG/xGA per match (fixture difficulty, home/away splits, form trends), player shots, key passes, xGChain, xGBuildup |
| FotMob (unofficial API) | 12-month match logs in **every competition** (PL, UCL/UEL/UECL, FA Cup, EFL Cup, internationals): minutes, starts, bench, position played, rating, G/A, home/away; injuries; squads |
| ESPN (unofficial API) | upcoming UCL/UEL/UECL/FA Cup/EFL Cup fixtures for PL clubs (midweek congestion) |

FBref was considered, but it sits behind Cloudflare bot protection and lost its detailed Opta stats in 2025, so it isn't used. FotMob and ESPN are unofficial: if either fails, the app falls back to Premier League data and the footer says so. If a player is matched to the wrong FotMob player, add `{"<fpl id>": <fotmob id>}` to `mappings.json`.

### Pipeline

1. **Team ratings**: each team's attack and defence strength comes from 70% npxG and 30% actual goals, shrunk towards last season's rating. Promoted sides start with a weak prior.
2. **Player rates**: xG/90, xA/90, saves, defensive contributions, bonus and cards. This season is blended with last season and a positional average.
3. **Minutes**: weighted from recent PL appearances and adjusted using all competitions:
   - **Back fit**: when PL minutes are low because of an absence, starts in other competitions lift the projection.
   - **Role**: the position played recently vs usually, e.g. a winger now at striker (more attacking output) or a CAM dropped to DM (less).
   - **Injury returns**: FPL's flag is official. FotMob's expected-return date only shapes the timeline once FPL rules a player out.
4. **Heavy fixture load** (12 months, per player): matches after ≤3.5 days' rest or a 150+ minute week are compared with normal-rest matches on start rate, minutes, G+A/90 and rating. Each comparison is shrunk towards the league-average effect, which is measured from about 400 players. The resulting multipliers apply to every upcoming PL fixture that follows a midweek European or cup match, or a heavy international window (⚡).
5. **Injury risk**: acute:chronic workload ratio (7-day vs 28-day minutes), previous absences and age. Workload and age effects are measured across the league and blended with published research; previous-absence risk uses the published figure only. Risk lowers availability in each later gameweek.
6. **Return to form**: absences (in-season gaps of 18+ days) are graded short, medium or long. League-wide curves show minutes and rating in the first 5 matches back. Each player's own past returns make them faster or slower than the curve, and the ramp is applied to upcoming fixtures.
7. **Expected points** per fixture, using FPL's live scoring rules: appearance, goals, assists, clean sheet, goals conceded, saves, defensive-contribution threshold, bonus and cards. Double gameweeks are summed and blanks score 0.
8. **Optimiser** (MILP via HiGHS): squad, XI and captain for every GW in the horizon, with true selling prices, the 3-per-team rule, formation and −4 hits. It runs for 0, 1, 2 and 3 transfers.
9. **Verdicts**: HOLD / WATCH / SELL / BENCH against the best affordable like-for-like option. Reasons include luck (G−xG), fixture swings, load record, role changes, injury risk and return state.
10. **Chips**: every chip is simulated in every GW of the current window: Wildcard (6-GW rebuild vs normal transfers), Free Hit (one-week optimal squad), Bench Boost (your bench, and one prepared with free transfers) and Triple Captain. With a mini-league loaded, gains are discounted by the chance that rivals play the same chip that week.
11. **Track record**: before every deadline, XPERT snapshots its projection for every player plus the exact advice it gave you. After the GW it scores both against reality (error per player, projection/result correlation, the captain's rank, net points from the recommended transfers) and feeds a capped calibration adjustment back into the model.
12. **Mini-league**: rival squads, captaincy, league effective ownership, threats and differentials, chips left, projected gaps, and a chase-or-shield strategy hint.
13. **Insights**: charts with auto-written takeaways (home vs away attack and defence, the value map of xP vs price, finishing luck, team form, return-to-form curves, league-wide fatigue effects). Colours are checked for colour-blind safety, and every chart has a "Show data" table.
14. **Managers**: for each club's current manager, their last ~60 league matches across the top-5 European leagues, covering shape (back three vs back four), xG + xA per 90 by role against the norm, main contributors, FPL points by position, and which current players fit that manager's most productive roles.
15. **Planner** (10 GWs, PlanFPL-style): transfers, chips and captains per GW, with free-transfer, hit, bank and squad-validity tracking. Plans are named and compared side by side.
16. **Live**: live points with auto-subs, provisional bonus (top 3 BPS per match, FPL tie rules), defensive-contribution progress, a bonus race, and a live mini-league table.
17. **Prices**: FPL's own price-change progress and its projections for the next 3 updates. Rises and falls due by tomorrow appear on transfer suggestions.
18. **Top 10k & experts**: a sample of ~1,050 top-10k teams covering captaincy, EO, ownership, transfers, hits, chips, the template team and your exposure to it. You can also track expert team IDs.
19. **Team News**: predicted line-ups with start % and expected minutes, an injury tracker (FPL news, FotMob return dates, linked BBC Sport and Sky Sports articles) and a yellow-card suspension watch.
20. **Best XI**: the best possible £100m squad for each upcoming GW, plus the official Dream Teams of finished GWs.

---

## Run it

```bash
pip install -r requirements.txt
python app.py            # → http://127.0.0.1:5000
```

On Windows you can double-click `run.bat`. Sign in, enter your Team ID (it's in the URL on the FPL "Points" page) and press **Analyse**. The first run downloads every player's history and match log, which takes about a minute. After that, data comes from the cache.

---

## Accounts

Invite-only. On a first visit, each invited email chooses a username and password. Each account keeps its own team ID, mini-league, plans, experts, filters and last-open tab. Everyone else is refused.

- **Invite list:** the `ALLOWED_EMAILS` env var (comma-separated). If that isn't set, `allowed_emails.txt` (one email per line, kept out of git). If neither exists, only the owner can sign in.
- **Forgot password:** emails a one-time link (valid 30 minutes) if `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER` and `SMTP_PASS` are set. For Gmail, use `smtp.gmail.com`, port 587 and a Google app password. Without these, the link is printed in the server log for the admin to pass on.
- **Admin tool:** `python manage_users.py list | reset-password <email> | delete <email>`.

---

## Hosting

`python app.py` serves on 127.0.0.1:5000. With `PORT` set, it serves on 0.0.0.0:$PORT using waitress. The `Dockerfile` keeps all state in `/data`, so mount a persistent volume there. Step-by-step Oracle Cloud instructions are in [`deploy/DEPLOY.md`](deploy/DEPLOY.md).

| Env var | Purpose |
|---|---|
| `DATA_DIR` | where accounts, settings, the secret key and the cache live (persistent) |
| `SECRET_KEY` | session signing key (auto-generated in `DATA_DIR` if unset) |
| `SECURE_COOKIES=1` | when served over https |
| `BASE_URL` | public URL used in password-reset emails |
| `ALLOWED_EMAILS`, `SMTP_*` | see Accounts |

The app needs about 700 MB of RAM at peak and a persistent disk.

---

## Data freshness

Nothing is fetched live per click. Each source is cached on disk and re-downloads by itself once stale: FPL prices and news after 30 minutes, fixtures after 30 minutes, Understat stats after 6 hours, FotMob match logs after 6–12 hours, and player histories after 12 hours. The header shows when each was last updated; hover it for the full list.

**Refresh data** forces a re-download of everything that can change. Historical data is never re-downloaded because it never changes: finished-match line-ups, past seasons and the FPL archive.

---

<sub>Built by <a href="https://aryansatwani.github.io">Aryan Satwani</a>. Not affiliated with the Premier League, UEFA or Formula 1. Projections are estimates, not guarantees.</sub>
