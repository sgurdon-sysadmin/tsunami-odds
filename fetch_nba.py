"""Pull FanDuel NBA alternate-line props and save odds/nba_latest.json. Uses its own API key and credit budget.
Usage: python fetch_nba.py [--force] [--teams "Lakers,Celtics"]     (needs ODDS_API_KEY env var)
       python fetch_nba.py --plan        prints today's pull time as a unix time, or "none" (free)

Credits: 2 per day for game lines, plus 1 per game per prop market. The credits left are split evenly over the days
left in the month. 500 a month covers about 3 games a night; a bigger plan covers every game with no code change.
Games are picked by closest spread (starters are less likely to sit out a fourth quarter). --teams overrides that.
"""
import calendar, json, os, sys
from datetime import datetime, timezone
import fetch_odds as f

KEY, PATH = f.SPORTS["nba"], "odds/nba_latest.json"
CORE = ["player_points_alternate", "player_rebounds_alternate", "player_assists_alternate", "player_threes_alternate"]
EXTRA = ["player_points_rebounds_assists_alternate", "player_points_rebounds_alternate",   # only once every game is covered
         "player_points_assists_alternate", "player_rebounds_assists_alternate"]


def spread(g):
    pts = [abs(o["point"]) for b in g["bookmakers"] for m in b["markets"] if m["key"] == "spreads" for o in m["outcomes"]]
    return min(pts, default=99)


def budget(left, now, games):
    """-> (number of games, prop markets) for today."""
    d = now.astimezone(f.ET)
    days = calendar.monthrange(d.year, d.month)[1] - d.day + 1
    today = left // days - 2
    n = min(games, today // len(CORE))
    if n < 1 and left >= 2 + len(CORE):
        n = 1
    extra = max(0, today // n - len(CORE)) if n and n == games else 0
    print(f"budget: {left} credits, {days} days left this month -> {n} of {games} games")
    return n, CORE + EXTRA[:extra]


def main(force=False, teams="", now=None):
    now = now or datetime.now(timezone.utc)
    if not force and f.already_saved(PATH, now):
        print("today's slate is already saved, skipping (0 credits)"); return
    events, left = f.get(f"/sports/{KEY}/events")          # free
    slate = f.today_only(events, now)
    if not slate:
        print("no upcoming games today, skipping (0 credits)"); return
    n, markets = budget(int(float(left)), now, len(slate))
    if not n:
        print("not enough credits left for a pull"); return
    lines, left = f.get(f"/sports/{KEY}/odds", bookmakers=f.BOOKS, markets=f.GAME_MARKETS, oddsFormat="american")
    lines = {g["id"]: g.get("bookmakers", []) for g in lines}
    for g in slate:
        g["bookmakers"], g["props"] = lines.get(g["id"], []), []
    want = [t.strip().lower() for t in teams.split(",") if t.strip()]
    picks = [g for g in slate if any(t in (g["home_team"] + "|" + g["away_team"]).lower() for t in want)] if want else slate
    if not picks:
        sys.exit(f"no game left today matches: {teams}")
    got = 0
    for g in sorted(picks, key=spread):
        if got == n:
            break
        try:
            ev, left = f.get(f"/sports/{KEY}/events/{g['id']}/odds", bookmakers=f.BOOKS, markets=",".join(markets), oddsFormat="american", includeLinks="true")
            g["props"] = ev.get("bookmakers", [])
        except Exception as e:                             # keep going if one game fails
            g["props_error"] = type(e).__name__
        got += bool(g["props"])                            # a game with nothing posted is free, so try the next one
        print(f"  {g['away_team']} @ {g['home_team']} (spread {spread(g)}): {sum(len(m['outcomes']) for b in g['props'] for m in b['markets'])} prices")
    if not got:
        print("FanDuel has no props up yet; nothing saved, a later try will pull again"); return
    out = {"sport": "nba", "slate_date": str(now.astimezone(f.ET).date()), "fetched_at": now.isoformat(), "credits_remaining": left,
           "books": f.BOOKS, "prop_markets": ",".join(markets), "games": slate}
    os.makedirs("odds", exist_ok=True)
    with open(PATH, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"nba: props for {got} of {len(slate)} games, credits left {left}")


if __name__ == "__main__":
    a = sys.argv[1:]
    if "--plan" in a:
        now = datetime.now(timezone.utc)
        at = None if f.already_saved(PATH, now) else f.plan(f.today_only(f.get(f"/sports/{KEY}/events")[0], now))
        print(int(at.timestamp()) if at else "none")
    else:
        main("--force" in a, a[a.index("--teams") + 1] if "--teams" in a else "")
