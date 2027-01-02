"""Notion numbers for Tsunami Bets: odds credits for both keys, and results of the bets tracked on the dashboards.
Usage: python track.py nba_bets.txt nfl_bets.txt [out.md]
The two files are the dashboards' saved bets as db_list returns them (one JSON object a line, or a JSON list).
Run in a full clone (git fetch origin nba). Reads only: it never pulls odds, so it costs no credits.
Each bet counts as $1. No stat line for a leg = the bet is void."""
import calendar, csv, io, json, math, re, subprocess, sys, unicodedata, urllib.request
from datetime import date as Date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import pandas as pd
import fetch_odds as F

ET, TOTAL = ZoneInfo("America/New_York"), 500
SDV = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
GAMES = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
NBA_KEY_START = "2027-01-02T20"          # before this, NBA pulls used the NFL key
us = lambda o: f"{o:+,.0f}"
dec = lambda o: 1 + o / 100 if o > 0 else 1 - 100 / o
toUs = lambda d: (d - 1) * 100 if d >= 2 else -100 / (d - 1)
day = lambda d: f"{d:%b} {d.day}"


def norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", re.sub(r"\b(jr|sr|ii|iii|iv|v)\b\.?", "", s))


# ---------------------------------------------------------------- credits
def pulls(ref, path, since):
    git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout
    out = []
    for c in git("log", "--format=%H", "--since=45 days ago", ref, "--", path).split():
        d = json.loads(git("show", f"{c}:{path}"))
        if d["fetched_at"] >= since and d.get("credits_remaining") is not None:
            out.append((datetime.fromisoformat(d["fetched_at"]).astimezone(ET), int(float(d["credits_remaining"])), len(d.get("prop_markets", "").split(","))))
    return sorted(set(out))


def season(today): return today.year + (today.month >= 8)


def nba_days(today):
    path, _ = urllib.request.urlretrieve(SDV + f"espn_nba_schedules/nba_schedule_{season(today)}.parquet")
    return pd.to_datetime(pd.read_parquet(path).date, utc=True).dt.tz_convert(ET).dt.date.value_counts().to_dict()


def nfl_days(today):
    with urllib.request.urlopen(GAMES, timeout=60) as r:
        days = [g["gameday"] for g in csv.DictReader(io.StringIO(r.read().decode())) if g["gameday"] >= str(today)]
    last = max(days, default="")
    for start, n in F.PLAYOFFS:
        if start > last: days += [start] * n
    return pd.Series([Date.fromisoformat(d) for d in days]).value_counts().to_dict() if days else {}


def forecast(sport, left, days, today, cap):
    """Play the rest of the month with the feed's own budget rules. -> (run-out day or None, credits left at month end)"""
    end = Date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])
    todo = sorted(d for d in days if today <= d <= end)
    for i, d in enumerate(todo):
        if left < 6: return d, left
        if sport == "NBA":
            n = max(1, min(days[d], (left // ((end - d).days + 1) - 2) // 4)); left -= 2 + 4 * n
        else:
            use = [x for x in todo[i:] if str(x) <= F.BET_UNTIL or str(d) > F.BET_UNTIL]; games = sum(days[x] for x in use)
            n = min(cap, max(F.CORE, (left - 3 * len(use)) // games), (left - 3) // days[d]); left -= 3 + n * days[d]
        left = max(left, 0)
    return None, left


def credits(today):
    rows = ["| Key | Used last 7 days | Used this month | Remaining | Monthly total | Expected to run out |", "|---|---|---|---|---|---|"]
    for sport, ref, path, since, days in (("NBA", "origin/nba", "odds/nba_latest.json", NBA_KEY_START, nba_days), ("NFL", "origin/main", "odds/nfl_latest.json", "", nfl_days)):
        p = pulls(ref, path, since); prev, used, cap = TOTAL if sport == "NBA" else None, 0, 14
        for t, rem, m in p:
            spent = 0 if prev is None else TOTAL - rem if rem > prev else prev - rem
            used += spent if t.date() > today - timedelta(days=7) else 0
            prev, cap = rem, m
        fresh = bool(p) and (p[-1][0].year, p[-1][0].month) == (today.year, today.month)
        left = p[-1][1] if fresh else TOTAL; total = TOTAL if left <= TOTAL else 20000
        start = today + timedelta(days=1) if fresh and p[-1][0].date() == today else today
        out, end = forecast(sport, left, days(today), start, cap) if start.month == today.month else (None, left)
        rows.append(f"| {sport} | {used} | {total - left} | {left} | {total:,} | {'**' + day(out) + '**' if out else f'Not this month, about {end} left at month end'} |")
    return rows


# ---------------------------------------------------------------- tracked bets
def read(path):
    bets = []
    try: text = open(path).read()
    except OSError: return bets
    for ln in text.splitlines():
        try: x = json.loads(ln)
        except ValueError: continue
        for d in x if isinstance(x, list) else x.get("docs", [x]) if isinstance(x, dict) else []:
            b = d.get("data", d) if isinstance(d, dict) else {}
            if "legs" in b and "date" in b: bets.append({**b, "legs": json.loads(b["legs"]) if isinstance(b["legs"], str) else b["legs"]})
    return bets


NBA = {"points": ["points"], "rebounds": ["rebounds"], "assists": ["assists"], "threes": ["three_point_field_goals_made"]}
for a in ("points + rebounds", "points + assists", "rebounds + assists", "points + rebounds + assists"): NBA[a] = a.split(" + ")
NFL = {"receiving yards": ["receiving_yards"], "receptions": ["receptions"], "rushing yards": ["rushing_yards"], "passing yards": ["passing_yards"], "passing TDs": ["passing_tds"],
       "pass + rush yards": ["passing_yards", "rushing_yards"], "rush + rec yards": ["rushing_yards", "receiving_yards"], "carries": ["carries"], "pass attempts": ["attempts"], "completions": ["completions"]}
WORK = {"receiving yards": "targets", "receptions": "targets", "rushing yards": "carries", "carries": "carries", "passing yards": "attempts", "passing TDs": "attempts",
        "completions": "attempts", "pass attempts": "attempts", "pass + rush yards": "attempts"}


def stats(sport, today):
    """One row per player-game, with date, team, name key."""
    if sport == "NBA":
        d = pd.concat([pd.read_parquet(urllib.request.urlretrieve(SDV + f"espn_nba_player_boxscores/player_box_{y}.parquet")[0]) for y in (season(today) - 1, season(today))])
        d["min"] = pd.to_numeric(d.minutes, errors="coerce"); d = d[d["min"] > 0].copy()
        d["date"], d["team"], d["key"] = d.game_date.astype(str).str[:10], d.team_abbreviation, d.athlete_display_name.map(norm)
        return d.sort_values("date")
    import nflreadpy as nfl
    y = today.year - (today.month <= 7); d = nfl.load_player_stats([y]).to_pandas(); s = nfl.load_schedules([y]).to_pandas()
    when = {(g.week, t): g.gameday for g in s.itertuples() for t in (g.home_team, g.away_team)}
    d["date"] = [when.get(k, "") for k in zip(d.week, d.team)]; d["key"] = d.player_display_name.map(norm)
    return d.sort_values("date")


def paid(b):
    """Decimal price with any FanDuel profit boost, which raises only the winnings."""
    return 1 + (dec(b["price"]) - 1) * (1 + float(b.get("boost") or 0) / 100)


def grade(b, d):
    """Adds result, per-leg actuals and plain reasons."""
    done = set(zip(d.team, d.date)) if len(d) else set(); sport = b["sport"]; notes, hits, void = [], 0, False
    b["price"] = b.get("fd_price") or (None if b["same_game"] else toUs(math.prod(dec(l["odds"]) for l in b["legs"])))
    if not all((l["team"], b["date"]) in done for l in b["legs"]):
        return {**b, "result": "waiting", "hits": 0, "notes": []}
    for l in b["legs"]:
        name, need = f"{l['player']} {l['line']} {l['stat']}", int(l["line"].rstrip("+"))
        h = d[(d.key == norm(l["player"])) & (d.team == l["team"])]; g = h[h.date == b["date"]]; past = d[(d.key == norm(l["player"])) & (d.date < b["date"])].tail(10)
        if g.empty: void = True; notes.append(f"{name}: did not play"); continue
        g = g.iloc[0]; got = int(sum(float(g[c] or 0) if pd.notna(g[c]) else 0 for c in (NBA if sport == "NBA" else NFL)[l["stat"]])); ok = got >= need; hits += ok
        work = "min" if sport == "NBA" else WORK.get(l["stat"]); why = ""
        if not ok:
            now, usual = (float(g[work] or 0), float(past[work].fillna(0).mean())) if work and len(past) else (0, 0)
            unit = "minutes" if sport == "NBA" else work.replace("attempts", "pass attempts") if work else ""
            why = f", only {now:.0f} {unit if round(now) != 1 else unit[:-1]} (usually {usual:.0f})" if usual and now < .75 * usual else ", just short" if got >= .8 * need else f", despite his usual {unit}" if usual else ""
        notes.append(f"{name}: {'hit' if ok else 'missed'} with {got}{why}")
    return {**b, "result": "void" if void else "won" if hits == len(b["legs"]) else "lost", "hits": hits, "notes": notes}


def quality(b):
    """Was it a good bet before the game, by our model and the stats shown? Independent of the result."""
    p, k = float(b["model"]), 1 + float(b.get("boost") or 0) / 100; fair, out = toUs(1 + (1 / p - 1) / k), []; with_b = f", with the {k - 1:.0%} boost" if k > 1 else ""
    chance = f"{p:.1%}" if p < .1 else f"{p:.0%}"
    if b["price"]: good = paid(b) * p >= 1; out.append(f"{'Good' if good else 'Bad'} price: {us(b['price'])} against the {us(fair)} our model needed{with_b} ({chance} chance)")
    else: out.append(f"Price unknown, so no verdict. Our model needed {us(fair)}{with_b} ({chance} chance)")
    cold = [l["player"] for l in b["legs"] if l["games"] and l["hits"] / l["games"] <= .3]; tough = [l["player"] for l in b["legs"] if l["allowed_rank"] >= 22]; weak = [l["player"] for l in b["legs"] if l["trust"] == "Weaker"]
    for who, text in ((cold, "had cleared the line in 3 or fewer of the last 10"), (tough, "faced one of the stingiest defenses against his position"), (weak, "is in a stat our model is weak at")):
        if who: out.append(f"{', '.join(dict.fromkeys(who))} {text}")
    return ". ".join(out) + "."


def record(bets, today):
    rows = ["| Period | Bets | Won | Lost | Void | Waiting | Legs hit | Wins our model expected | Return per $1 |", "|---|---|---|---|---|---|---|---|---|"]
    for n in (3, 7, 30):
        x = [b for b in bets if b["date"] >= str(today - timedelta(days=n))]; c = lambda r: [b for b in x if b["result"] == r]
        fin = c("won") + c("lost"); priced = [b for b in fin if b["price"]]
        roi = f"{sum(paid(b) - 1 if b['result'] == 'won' else -1 for b in priced) / len(priced):+.0%}" + (f" ({len(priced)} of {len(fin)} had a price)" if len(priced) < len(fin) else "") if priced else "n/a"
        rows.append(f"| Last {n} days | {len(x)} | {len(c('won'))} | {len(c('lost'))} | {len(c('void'))} | {len(c('waiting'))} | {sum(b['hits'] for b in fin)} of {sum(len(b['legs']) for b in fin)} | {sum(float(b['model']) for b in fin):.1f} | {roi} |")
    return rows


def main(nba, nfl, out="notion.md"):
    today = datetime.now(ET).date(); bets = []
    for sport, path in (("NBA", nba), ("NFL", nfl)):
        raw = [{**b, "sport": sport} for b in read(path) if b["date"] >= str(today - timedelta(days=45))]
        d = stats(sport, today) if raw else None
        bets += [grade(b, d) for b in raw]
    bets.sort(key=lambda b: (b["date"], b.get("tracked_at", "")), reverse=True)
    fin = [b for b in bets if b["result"] != "waiting"][:5]
    now = datetime.now(ET)
    md = ["## Odds credits", "", f"Updated {day(now)}, {now.hour % 12 or 12}:{now:%M} {'p.m.' if now.hour >= 12 else 'a.m.'} ET. Refreshes every morning. Each feed spreads its credits over the games left this month.", "", *credits(today), "", "## My tracked bets", "", *record(bets, today), "", "### Last 5 results", ""]
    if fin:
        md += ["| Date | Bet | Result | What happened | Was it a good bet? |", "|---|---|---|---|---|"]
        md += [f"| {day(Date.fromisoformat(b['date']))} | {b['sport']}, {len(b['legs'])} {'leg' if len(b['legs']) == 1 else 'legs'}{', ' + us(b['price']) if b['price'] else ''} | {'✅ Won' if b['result'] == 'won' else '❌ Lost' if b['result'] == 'lost' else '➖ Void'} ({b['hits']} of {len(b['legs'])}) | {'<br />'.join(b['notes'])} | {quality(b)} |" for b in fin]
    else: md += ["Nothing graded yet. Tick legs on a dashboard, then press **Track this bet**."]
    open(out, "w").write("\n".join(md) + "\n"); print("\n".join(md))


if __name__ == "__main__":
    main(*sys.argv[1:])
