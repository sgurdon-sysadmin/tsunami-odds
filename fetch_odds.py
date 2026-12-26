"""Pull FanDuel odds from The Odds API and save a snapshot for Tsunami Bets.
Usage: python fetch_odds.py nfl|nba [--force]     (needs ODDS_API_KEY env var)

Credits: 1 per game per prop market FanDuel has posted, plus 1 per game-line market.
Checking the schedule is free, so days with no games cost nothing.
Without --force, a run is skipped if today's slate is already saved.
"""
import json, os, sys, urllib.parse, urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

BOOKS = "fanduel"            # up to 10 books cost the same as 1
GAME_MARKETS = "spreads,totals"
SPORTS = {"nfl": "americanfootball_nfl", "nba": "basketball_nba"}
PROPS = {
    # "alternate" = FanDuel's X+ ladders, where the plus-money yardage legs are
    "nfl": ["player_reception_yds_alternate", "player_receptions_alternate",
            "player_rush_yds_alternate", "player_pass_yds_alternate", "player_anytime_td"],
    "nba": ["player_points_alternate"],
}
ET = ZoneInfo("America/New_York")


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


def main(sport, force=False, now=None):
    now = now or datetime.now(timezone.utc)
    key, path = SPORTS[sport], f"odds/{sport}_latest.json"
    if not force and already_saved(path, now):
        print("today's slate is already saved, skipping (0 credits)"); return
    events, left = get(f"/sports/{key}/events")          # free
    slate = today_only(events, now)
    if not slate:
        print("no upcoming games today, skipping (0 credits)"); return
    lines, left = get(f"/sports/{key}/odds", bookmakers=BOOKS, markets=GAME_MARKETS, oddsFormat="american")
    lines = {g["id"]: g.get("bookmakers", []) for g in lines}
    for g in slate:
        g["bookmakers"] = lines.get(g["id"], [])
        try:
            ev, left = get(f"/sports/{key}/events/{g['id']}/odds", bookmakers=BOOKS,
                           markets=",".join(PROPS[sport]), oddsFormat="american")
            g["props"] = ev.get("bookmakers", [])
        except Exception as e:                           # keep going if one game fails
            g["props"], g["props_error"] = [], type(e).__name__
    out = {"sport": sport, "slate_date": str(now.astimezone(ET).date()), "fetched_at": now.isoformat(),
           "credits_remaining": left, "books": BOOKS, "prop_markets": ",".join(PROPS[sport]), "games": slate}
    os.makedirs("odds", exist_ok=True)
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
    found = {}
    for g in slate:
        for b in g["props"]:
            for m in b["markets"]:
                found[m["key"]] = found.get(m["key"], 0) + len(m["outcomes"])
    print(f"{sport}: {len(slate)} games, credits left {left}")
    for m in PROPS[sport]:
        print(f"  {m}: {found.get(m, 0)} FanDuel prices")


if __name__ == "__main__":
    main(sys.argv[1], "--force" in sys.argv)
