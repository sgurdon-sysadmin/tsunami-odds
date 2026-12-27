"""Pull FanDuel odds from The Odds API and save a snapshot for Tsunami Bets.
Usage: python fetch_odds.py nfl|nba [--force]     (needs ODDS_API_KEY env var)
       python fetch_odds.py nfl --plan            prints today's pull time as a unix time, or "none" (free)

Credits: 1 per game per prop market FanDuel has posted, plus 1 per game-line market.
Checking the schedule is free, so days with no games cost nothing.
Budget: NFL pulls split the credits left this month across the games left this month, so each pull
takes as many prop markets as it can afford, in the order listed in PROPS, and the month ends near 0.
Without --force, a run is skipped if today's slate is already saved.
"""
import json, os, sys, urllib.parse, urllib.request
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

BOOKS = "fanduel"            # up to 10 books cost the same as 1
GAME_MARKETS = "spreads,totals"
SPORTS = {"nfl": "americanfootball_nfl", "nba": "basketball_nba"}
PROPS = {   # most useful first; the first CORE markets are always pulled
    "nfl": ["player_reception_yds_alternate", "player_receptions_alternate",      # X+ ladders
            "player_rush_yds_alternate", "player_pass_yds_alternate", "player_anytime_td",
            "player_rush_reception_yds_alternate", "player_rush_attempts_alternate", "player_pass_tds_alternate",
            "player_pass_completions_alternate", "player_pass_attempts_alternate", "player_pass_rush_yds_alternate",
            "player_rush_attempts", "player_rush_reception_yds", "player_pass_tds",  # main over/under lines
            "player_pass_completions", "player_pass_attempts", "player_pass_rush_yds",
            "player_reception_yds", "player_rush_yds", "player_receptions", "player_pass_yds"],
    "nba": ["player_points_alternate"],
}
CORE = 5
# Playoff games aren't on the schedule until each round is set: (first day, games). Update each season.
# The budget is spent on games through BET_UNTIL (the second playoff round). Later pulls get whatever is left.
PLAYOFFS = [("2027-01-16", 6), ("2027-01-23", 4)]
BET_UNTIL = "2027-01-25"
ET = ZoneInfo("America/New_York")
# One pull per game day: in the morning, or in the evening if the first game kicks off at NIGHT or later.
NIGHT, MORNING_PULL, EVENING_PULL = time(17, 0), time(9, 30), time(17, 30)


def get(path, **params):
    params["apiKey"] = os.environ["ODDS_API_KEY"]
    url = f"https://api.the-odds-api.com/v4{path}?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r), r.headers.get("x-requests-remaining")


def today_only(games, now):
    """Games on today's Eastern date that haven't started."""
    keep = []
    for g in games:
        start = datetime.fromisoformat(g["commence_time"].replace("Z", "+00:00"))
        if start > now and start.astimezone(ET).date() == now.astimezone(ET).date():
            keep.append(g)
    return keep


def already_saved(path, now):
    try:
        with open(path) as f:
            old = json.load(f)
    except (OSError, ValueError):
        return False
    return old.get("slate_date") == str(now.astimezone(ET).date()) and any(g.get("props") for g in old["games"])


def plan(slate, now):
    """When to pull today's slate, in Eastern time. None if there are no games left today."""
    if not slate:
        return None
    first = min(datetime.fromisoformat(g["commence_time"].replace("Z", "+00:00")) for g in slate).astimezone(ET)
    return datetime.combine(first.date(), EVENING_PULL if first.time() >= NIGHT else MORNING_PULL, ET)


def et_day(event):
    return str(datetime.fromisoformat(event["commence_time"].replace("Z", "+00:00")).astimezone(ET).date())


def posted(key, slate):
    """Prop markets FanDuel has up for the first game (1 credit), so the budget isn't spent on empty ones."""
    try:
        r, left = get(f"/sports/{key}/events/{slate[0]['id']}/markets", bookmakers=BOOKS)
        return {m["key"] for b in r["bookmakers"] for m in b["markets"]}, left
    except Exception as e:
        print("market list unavailable:", type(e).__name__); return set(), None


def pick_markets(sport, events, slate, left, now, up):
    """As many markets as this month's remaining credits allow per remaining game."""
    markets, core = PROPS[sport], PROPS[sport][:CORE]
    if len(up & set(core)) >= 3:                          # skip the filter if props look taken down
        markets = [m for m in markets if m in up or m in core]
    if sport != "nfl" or left is None:
        return markets[:CORE]
    left, today = int(float(left)), str(now.astimezone(ET).date())
    days = [et_day(e) for e in events if datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00")) > now]
    last = max(days)
    days = [d for d in days if d[:7] == today[:7] and (d <= BET_UNTIL or today > BET_UNTIL)]
    for start, n in PLAYOFFS:                             # rounds later this month that aren't posted yet
        if start[:7] == today[:7] and start > max(today, last):
            days += [start] * n
    games, slates = len(days), len(set(days))
    n = (left - 3 * slates) // games                      # 3 = two game-line markets + the market list
    n = min(len(markets), max(CORE, n), max(0, (left - 2) // len(slate)))
    print(f"budget: {left} credits, {games} games on {slates} days left this month -> {n} prop markets")
    return markets[:n]


def main(sport, force=False, now=None):
    now = now or datetime.now(timezone.utc)
    key, path = SPORTS[sport], f"odds/{sport}_latest.json"
    if not force and already_saved(path, now):
        print("today's slate is already saved, skipping (0 credits)"); return
    events, left = get(f"/sports/{key}/events")          # free
    slate = today_only(events, now)
    if not slate:
        print("no upcoming games today, skipping (0 credits)"); return
    up, after = posted(key, slate) if sport == "nfl" else (set(), None)
    markets = pick_markets(sport, events, slate, after or left, now, up)
    if not markets:
        print("not enough credits left for a pull"); return
    lines, left = get(f"/sports/{key}/odds", bookmakers=BOOKS, markets=GAME_MARKETS, oddsFormat="american")
    lines = {g["id"]: g.get("bookmakers", []) for g in lines}
    for g in slate:
        g["bookmakers"] = lines.get(g["id"], [])
        try:
            ev, left = get(f"/sports/{key}/events/{g['id']}/odds", bookmakers=BOOKS,
                           markets=",".join(markets), oddsFormat="american")
            g["props"] = ev.get("bookmakers", [])
        except Exception as e:                           # keep going if one game fails
            g["props"], g["props_error"] = [], type(e).__name__
    out = {"sport": sport, "slate_date": str(now.astimezone(ET).date()), "fetched_at": now.isoformat(),
           "credits_remaining": left, "books": BOOKS, "prop_markets": ",".join(markets),
           "fanduel_has": sorted(m for m in up if m.startswith("player_")), "games": slate}
    os.makedirs("odds", exist_ok=True)
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
    found = {}
    for g in slate:
        for b in g["props"]:
            for m in b["markets"]:
                found[m["key"]] = found.get(m["key"], 0) + len(m["outcomes"])
    print(f"{sport}: {len(slate)} games, credits left {left}")
    for m in markets:
        print(f"  {m}: {found.get(m, 0)} FanDuel prices")


if __name__ == "__main__":
    if "--plan" in sys.argv:
        now = datetime.now(timezone.utc)
        saved = already_saved(f"odds/{sys.argv[1]}_latest.json", now)
        at = None if saved else plan(today_only(get(f"/sports/{SPORTS[sys.argv[1]]}/events")[0], now), now)
        print(int(at.timestamp()) if at else "none")
        sys.exit()
    main(sys.argv[1], "--force" in sys.argv)
