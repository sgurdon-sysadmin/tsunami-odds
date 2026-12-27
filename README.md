# 🌊 Tsunami Bets

**Version 1.0** · December 27, 2026

Automated NFL betting **research**. It pulls FanDuel prices, scores them with a model, and puts suggested same-game parlays on a dashboard, with a short summary in Notion and a phone notification when it is ready.

> Research only. It never places bets or logs in to a sportsbook. The model has not been shown to beat FanDuel yet. Nothing is guaranteed; all risk is mine.

**Dashboard:** https://claude.ai/artifact/1vgsibiTNN12waqtr9Hkzm (private: sign in to Claude to open it)

## How it works

1. **Odds and scoring (GitHub).** "Fetch odds" pulls FanDuel props, runs the model, and saves the results and every priced leg.
2. **Report (Claude).** The scheduled task "Tsunami Bets NFL" (claude.ai/code/routines) wakes several times a day, and `game_day.py` tells it which wake to use. It checks the suggested legs for injuries and role changes, refreshes the dashboard, adds the Notion page, and sends a phone notification.
3. **Grading (GitHub).** "Grade results" scores every leg and every suggested slip against the real stats.

## Schedule (Eastern)

| What | When |
|---|---|
| Odds + scoring, any day with an NFL game | 2 hours before the first kickoff |
| NFL report, same days | Ready about 1 hour before the first kickoff |
| Grading | Tue & Fri, 10:23 a.m. |
| Credit check | Wed, 8:47 p.m. |

GitHub often starts scheduled jobs hours late, so a try is queued every hour from well before each slate. Early ones hold until pull time, and only the first one through uses credits.

No games means no report and no credits used. Game days come from the live schedule, so holidays and playoffs are included automatically. NBA is paused until the NFL season is done.

## Reading the dashboard

- **All games (opens first):** one leg from each game that hasn't started, by highest chance or best value, plus a slip you build from any game. Legs from different games multiply; two from one game get FanDuel's lower same-game price.
- **Shaded bar:** the gap between FanDuel's implied chance and the model's. Wider is a bigger edge.
- **Slip:** 4 legs from one game. Shows the chance all hit and the lowest price worth taking. Tick legs to price your own.
- **Legs that beat FanDuel's price:** plus-money legs where the model's chance is higher than the price implies. **Matchup** shows what that position has done against the defense.
- **Last 3 / 5 / 10:** how often he cleared that exact line. For context only; it doesn't change the model.
- **Weaker stat:** the model barely beat a plain average there in testing (mostly quarterback stats).
- **Defense ranks:** 1st allows the most, so a low rank is a good matchup for the player.
- Touchdown legs aren't shown. The model's touchdown picks lost money in testing.

## Before you bet

1. Check the date and pull time at the top of the dashboard.
2. Check inactives, about 90 minutes before kickoff.
3. Check that FanDuel's price is still at or above the minimum.

## Common tasks

| I want to… | Do this |
|---|---|
| Pull odds now | GitHub → **Actions** → **Fetch odds** → **Run workflow** (uses credits) |
| Run a report now | Open the task, click **Run now**. If today already has a report, open that run and ask for another |
| Rebuild the report task | Copy `report_task.txt` into a new task |
| See how picks are doing | `results/summary.md` in this repo, or Track record on the dashboard |
| Change a rule, or pause everything | Ask Claude in the Tsunami Bets project |

## Odds API credits

The free plan gives 500 credits a month, and the feed is built to use them all. Each pull splits what's left across the month's remaining games and adds prop types as it can afford them. Extra pulls mean fewer prop types later that month. The January budget runs through the second playoff round.

## Rules

- FanDuel prices only, and only real ones. No prediction markets or exchanges.
- Plus-money legs with positive expected value. No stacking minus-odds legs.
- Injuries are reported but never change the model's numbers.
- All math is done in code.

## Files

| File | Purpose |
|---|---|
| `fetch_odds.py` | Pulls FanDuel odds and manages the credit budget |
| `tsunami_nfl.py` | The model: projections, scoring, logging, grading |
| `game_day.py` | Tells the report task whether it's time to run |
| `report_task.txt` | Instructions and schedule for the Claude report task |
| `report.py` | Builds the dashboard data and logs the suggested slips |
| `dashboard.html` | The dashboard page |
| `odds/` | Latest price snapshots |
| `results/` | Scores, logged legs and slips, grades |
| `.github/workflows/` | `odds.yml` (pull and score), `grade.yml` (grading) |
| Secret `ODDS_API_KEY` | API key, kept in GitHub Secrets. Never commit it. |

## Maintenance

- **Each season:** update `PLAYOFFS` and `BET_UNTIL` in `fetch_odds.py`.
- **March 14, 2027 (clocks go forward):** move the time in `grade.yml` one hour earlier. Reverse it on November 7, 2027. `odds.yml` follows Eastern time by itself.
- **Each September:** GitHub turns schedules off after 60 days with no repo activity. If so, turn Fetch odds back on under Actions.
