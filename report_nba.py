"""Build the Tsunami Bets NBA dashboard data from results/nba/latest. Same rows and rules as report.py (NFL).
Usage: python report_nba.py [notes.json] [out.json]     notes.json is the same as for report.py
Also writes results/nba/slips_DATE.csv so grade can score the suggested slips. Only games with pulled props are shown."""
import json, math, os, re, sys
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import tsunami_nba as T

ET, R = ZoneInfo("America/New_York"), T.OUT + "/"
STAT = {"pts": "points", "reb": "rebounds", "ast": "assists", "3pm": "threes", "pr": "points + rebounds", "pa": "points + assists",
        "ra": "rebounds + assists", "pra": "points + rebounds + assists"}
GROUP = {"PG": "guard", "SG": "guard", "G": "guard", "SF": "forward", "PF": "forward", "F": "forward", "C": "center"}
WEAKER = set()                 # stats that barely beat a plain average in tsunami_nba.py backtest
MIN_PICK, LEGS = 0.35, 4


def save_slips(date, open_games, legs, final):
    """Started games stay as they were, and a checked slip beats an automatic one."""
    f = f"{R}slips_{date}.csv"
    old = pd.read_csv(f) if os.path.exists(f) else pd.DataFrame(columns=["game", "source"])
    if not final: open_games = open_games - set(old.game[old.source == "checked"])
    new = pd.DataFrame([dict(date=date, **{k: l[k] for k in ("game", "player", "player_id", "team", "market", "line", "odds", "model")},
                             source="checked" if final else "auto") for l in legs if l["game"] in open_games])
    both = [d for d in (old[~old.game.isin(open_games)], new) if len(d)]
    if both: pd.concat(both).to_csv(f, index=False)
    elif os.path.exists(f): os.remove(f)


def fanduel_ids(odds, markets):
    """(player, market, "X+") -> "marketId:selectionId" from FanDuel's bet-slip links. Empty for pulls made without links."""
    out = {}
    for g in odds["games"]:
        for b in g.get("props", []):
            for m in b["markets"]:
                for o in m["outcomes"]:
                    k = re.search(r"marketId(?:\[0\]|%5B0%5D)?=([\d.]+)&selectionId(?:\[0\]|%5B0%5D)?=(\d+)", o.get("link") or "")
                    if k and b["key"] == "fanduel" and o["name"] == "Over" and o.get("point") is not None:
                        out[T.norm(o["description"]), markets.get(m["key"].replace("_alternate", "")), f"{math.ceil(o['point'])}+"] = f"{k[1]}:{k[2]}"
    return out


def print_links(legs):
    """One line per suggested slip, for the report."""
    for game in dict.fromkeys(l["game"] for l in legs if l["picked"]):
        ids = [l.get("fd") for l in legs if l["picked"] and l["game"] == game]
        if all(ids):
            print(f"FANDUEL LINK {game}: https://sportsbook.fanduel.com/addToBetslip?" + "&".join(f"marketId[{i}]={x.split(':')[0]}&selectionId[{i}]={x.split(':')[1]}" for i, x in enumerate(ids)))


def main(notes_path=None, out="dashboard.json"):
    notes = json.load(open(notes_path)) if notes_path else {}
    gone = {T.norm(n) for n in notes.get("exclude", []) + notes.get("inactive", [])}
    odds = json.load(open("odds/nba_latest.json")); date = odds["slate_date"]; year = T.season_of(date)
    s = pd.read_csv(R + "latest/scored.csv")
    if s.date.iloc[0] != date: sys.exit(f"scores are for {s.date.iloc[0]}, odds are for {date}")
    s = s[~s.player.map(T.norm).isin(gone)]
    d = T.load(year); d = d[d.date < date]; d["group"] = d.athlete_position_abbreviation.map(GROUP)
    abbr = d.drop_duplicates("team_display_name", keep="last").set_index("team_display_name").team_abbreviation.to_dict()
    name = lambda t: abbr[T.TEAM.get(t, t)]
    by_id = {int(k): v for k, v in d.groupby("athlete_id")}
    now = d[(d.season == year) & d.group.notna()]
    per_game = now.groupby(["opponent_team_abbreviation", "group", "game_id"])[T.STATS].sum()
    allowed = per_game.groupby(level=[0, 1]).mean(); ranks = allowed.groupby(level=1).rank(ascending=False, method="min").astype(int)

    def faced(defense, group, market, need):
        """Best game at this position against this defense, last 5 games."""
        x = now[(now.opponent_team_abbreviation == defense) & (now.group == group)].sort_values(market, ascending=False)
        x = x.drop_duplicates("game_id").sort_values("date").tail(5); v = x[market].astype(int)
        return "|".join(f"{int(k[5:7])}/{int(k[8:])} {n} ({t}):{a}" for k, n, t, a in zip(x.date, x.athlete_display_name, x.team_abbreviation, v)), int((v >= need).sum()), len(x)

    rows, opp, open_games = [], {}, set()
    priced = [g for g in odds["games"] if g.get("props")]
    for i, g in enumerate(sorted(priced, key=lambda g: g["commence_time"])):
        a, h = name(g["away_team"]), name(g["home_team"]); game = f"{a} @ {h}"; opp[a], opp[h] = h, a
        start = datetime.fromisoformat(g["commence_time"].replace("Z", "+00:00")); t = start.astimezone(ET)
        if start > datetime.now(start.tzinfo): open_games.add(game)
        m = {k["key"]: k["outcomes"] for b in g["bookmakers"] for k in b["markets"]}
        fav = min(m["spreads"], key=lambda o: o["point"]) if "spreads" in m else None
        rows.append(dict(kind="game", game=game, order=i, kickoff=f"{t.hour % 12 or 12}:{t:%M} {'p.m.' if t.hour >= 12 else 'a.m.'}", start=start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                         favorite="No spread" if not fav else "Pick'em" if fav["point"] == 0 else f"{name(fav['name'])} {fav['point']:g}", total=m["totals"][0]["point"] if "totals" in m else "TBD"))
        for team in (a, h):
            for q in ("guard", "forward", "center"):
                v, k = allowed.loc[(team, q)], ranks.loc[(team, q)]
                rows.append(dict(kind="defense", game=game, team=team, pos=q.capitalize() + "s", **{n: round(float(v[c]), 1) for n, c in (("pts", "pts"), ("reb", "reb"), ("ast", "ast"), ("threes", "3pm"))},
                                 **{n + "_rank": int(k[c]) for n, c in (("pts", "pts"), ("reb", "reb"), ("ast", "ast"), ("threes", "3pm"))}))
    picks = {(k, T.norm(p), m, l) for k, v in notes.get("picks", {}).items() for p, m, l in v}
    legs, ids = [], fanduel_ids(odds, T.FEED)
    for (pid, mkt), x in s[s.eligible & (s.model >= .2)].groupby(["player_id", "market"]):
        chosen = x[[(g, T.norm(p), mkt, l) in picks for g, p, l in zip(x.game, x.player, x.line)]]
        r = (chosen if len(chosen) else x.sort_values("model", ascending=False)).iloc[0]
        h = by_id[int(pid)].tail(10); need = int(r.line[:-1]); hit, de, q = h[mkt] >= need, opp[r.team], h.group.iloc[-1]
        if pd.isna(q): continue
        vs, vs_hits, vs_games = faced(de, q, mkt, need)
        legs.append(dict(kind="leg", game=r.game, player=r.player, team=r.team, market=mkt, player_id=int(pid), stat=STAT[mkt], line=r.line, fd=ids.get((T.norm(r.player), mkt, r.line)), odds=int(r.odds), model=float(r.model),
                         implied=float(r.fd_implied), ev=float(r.ev), hits3=int(hit.tail(3).sum()), hits5=int(hit.tail(5).sum()), hits=int(hit.sum()), games=len(h), pos=q, defense=de,
                         allowed=round(float(allowed[mkt][de, q]), 1), allowed_rank=int(ranks[mkt][de, q]), vs=vs, vs_hits=vs_hits, vs_games=vs_games,
                         trust="Weaker" if mkt in WEAKER else "Stronger", picked=len(chosen) > 0))
    for game in {l["game"] for l in legs} - set(notes.get("picks", {})):
        slip, per = [], {}
        for l in sorted((l for l in legs if l["game"] == game), key=lambda l: -l["ev"]):
            if l["model"] >= MIN_PICK and per.get(l["player"], 0) < 2 and len(slip) < LEGS:
                slip.append(l); per[l["player"]] = per.get(l["player"], 0) + 1
        for l in slip if len(slip) == LEGS else []: l["picked"] = True
    print_links(legs)
    save_slips(date, open_games, [l for l in legs if l["picked"]], bool(notes_path))
    rows += [{k: v for k, v in l.items() if k not in ("market", "player_id")} for l in sorted(legs, key=lambda l: -l["ev"])]
    # last 10 games against FanDuel's line: the rung priced closest to even
    for (pid, mkt), x in s[~s.low_minutes].groupby(["player_id", "market"]):
        near = x.iloc[(x.fd_implied - .525).abs().argsort().iloc[0]]; h = by_id[int(pid)].tail(10); line = int(near.line[:-1]) - .5
        if abs(near.fd_implied - .525) > .15 or mkt not in ("pts", "reb", "ast", "3pm"): continue
        rows.append(dict(kind="line", game=near.game, player=near.player, team=near.team, stat=STAT[mkt], fd_line=line, model_line=int(near.model_line), overs=int((h[mkt] > line).sum()), games=len(h),
                         log="|".join(f"{int(k.date[5:7])}/{int(k.date[8:])} vs {k.opponent_team_abbreviation}:{int(v)}" for k, v in zip(h.itertuples(), h[mkt]))))
    for game, lines in notes.get("notes", {}).items(): rows += [dict(kind="note", game=game, text=t) for t in lines]
    rec = dict(kind="record", legs=0)
    if os.path.exists(R + "graded.csv"):
        g = pd.read_csv(R + "graded.csv"); g = g[g.eligible & g.hit.notna()]
        if len(g): rec = dict(kind="record", legs=len(g), players=len(g[["date", "player_id"]].drop_duplicates()), said=float(g.model.mean()), hit=float(g.hit.mean()), roi=float(g.units.mean()))
    if os.path.exists(R + "slips_graded.csv"):
        g = pd.read_csv(R + "slips_graded.csv"); g = g[g.result != "void"]
        if len(g): rec.update(slips=len(g), slips_won=int((g.result == "won").sum()), slips_expected=round(float(g.model.sum()), 1), slips_close=int((g.hits == g.legs - 1).sum()))
    pulled, day = datetime.fromisoformat(odds["fetched_at"]).astimezone(ET), datetime.fromisoformat(date)
    rec.update(slate=f"{day:%A}, {day:%b} {day.day}", unpriced=len(odds["games"]) - len(priced), pulled=f"{pulled.hour % 12 or 12}:{pulled:%M} {'p.m.' if pulled.hour >= 12 else 'a.m.'} ET"); rows.append(rec)
    json.dump({"rows": rows, "meta": [{"label": "Prices", "value": f"FanDuel, pulled {rec['pulled']} on {date}"}, {"label": "Model", "value": "tsunami_nba.py v0.2 (experimental)"},
                                      {"label": "report_nba.py", "value": open(__file__).read(), "type": "code", "lang": "python"}]}, open(out, "w"), allow_nan=False)
    print(out, pd.Series([r["kind"] for r in rows]).value_counts().to_dict())


if __name__ == "__main__":
    main(*sys.argv[1:])
