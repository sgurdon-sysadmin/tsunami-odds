"""Build the Tsunami Bets dashboard data from results/latest.
Usage: python report.py [notes.json] [out.json]
notes.json (optional): {"exclude": [names], "inactive": [names], "picks": {"WAS @ MIN": [["Player", "market", "8+"], ...]},
                        "notes": {"WAS @ MIN": ["short line", ...]}}
Also writes results/slips_DATE.csv so grade can score the suggested slips.
Board = the safest plus-money rung with positive EV for each player and stat. A game gets a slip only with 4 such legs."""
import json, math, os, re, sys
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import nflreadpy as nfl
import tsunami_nfl as T

R = "results/latest/"
STAT = {"receiving_yards": "receiving yards", "receptions": "receptions", "rushing_yards": "rushing yards",
        "passing_yards": "passing yards", "passing_tds": "passing TDs", "pass_rush_yards": "pass + rush yards",
        "rush_rec_yards": "rush + rec yards", "carries": "carries", "attempts": "pass attempts", "completions": "completions"}
# Stats where the model clearly beat a plain starter average in the 2026 backtest (weeks 6-16)
STRONGER = {("receiving_yards", "WR"), ("receiving_yards", "TE"), ("receptions", "WR"), ("receptions", "TE"),
            ("rushing_yards", "RB"), ("rush_rec_yards", "RB"), ("carries", "RB")}
MIN_PICK, LEGS = 0.35, 4
ROUND = {"WC": "Wild card", "DIV": "Divisional round", "CON": "Conference championships", "SB": "Super Bowl"}


def save_slips(date, gkey, sch, legs, final):
    """Keep the slip shown before kickoff: started games stay as they were, and a checked slip beats an automatic one."""
    f, now = f"results/slips_{date}.csv", datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M")
    open_games = {f"{g.away_team} @ {g.home_team}" for g in sch.itertuples() if f"{g.gameday} {g.gametime}" > now}
    old = pd.read_csv(f) if os.path.exists(f) else pd.DataFrame(columns=["game", "source"])
    if not final:
        open_games -= set(old.game[old.source == "checked"])
    new = pd.DataFrame([dict(date=date, gkey=gkey, game=l["game"], player=l["player"], player_id=l["player_id"], team=l["team"], market=l["market"],
                             line=l["line"], odds=l["odds"], model=l["model"], source="checked" if final else "auto") for l in legs if l["game"] in open_games])
    both = [d for d in (old[~old.game.isin(open_games)], new) if len(d)]
    if both:
        pd.concat(both).to_csv(f, index=False)
    elif os.path.exists(f):
        os.remove(f)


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
    odds = json.load(open("odds/nfl_latest.json"))
    date = open(R + "slate_date.txt").read().strip()
    year = int(date[:4]) - (int(date[5:7]) <= 2)
    s, proj = pd.read_csv(R + "scored.csv"), pd.read_csv(R + "projections.csv")
    pos = proj.set_index("player").pos.to_dict()
    s = s[~s.player.map(T.norm).isin(gone)]
    sch = nfl.load_schedules([year]).to_pandas()
    sch = sch[sch.gameday == date].sort_values(["gametime", "game_id"])
    ps = T.combos(nfl.load_player_stats([year - 1, year]).to_pandas())
    ps["gkey"] = ps.season * 100 + ps.week
    this = int(sch.season.iloc[0]) * 100 + int(sch.week.iloc[0])
    ps = ps[(ps.gkey < this) & (T.usage(ps) > 0)].sort_values("gkey")

    def last10(player, team, market):
        d = ps[ps.player_display_name == player]
        ids = d[d.team == team].player_id
        return d[d.player_id == ids.iloc[-1]].tail(10) if len(ids) else d.head(0)

    # what each defense has allowed this season, by position
    reg = ps[(ps.season == year) & ps.position.isin(["QB", "RB", "WR", "TE"])].copy()
    reg["yards"] = reg[["passing_yards", "rushing_yards", "receiving_yards"]].fillna(0).sum(axis=1).where(
        reg.position != "QB", reg.passing_yards.fillna(0))
    reg["td"] = (reg.rushing_tds.fillna(0) + reg.receiving_tds.fillna(0)).where(reg.position != "QB", reg.passing_tds.fillna(0))
    cols = list(STAT) + ["yards", "td"]
    per_game = reg.groupby(["opponent_team", "position", "gkey"])[cols].sum()
    allowed = per_game.groupby(["opponent_team", "position"]).mean()
    ranks = allowed.groupby("position").rank(ascending=False, method="min").astype(int)      # 1 = allows the most

    def faced(defense, position, market, need):
        """Best game at this position against this defense, last 5 games."""
        d = reg[(reg.opponent_team == defense) & (reg.position == position)].sort_values(market, ascending=False)
        d = d.drop_duplicates("gkey").sort_values("gkey").tail(5)
        v = d[market].fillna(0).astype(int)
        return "|".join(f"Wk {w} {n} ({t}):{x}" for w, n, t, x in zip(d.week, d.player_display_name, d.team, v)), int((v >= need).sum()), len(d)

    opp, game_of, rows, books = {}, {}, [], {}
    full = nfl.load_teams().to_pandas().set_index("team_name").team_abbr.to_dict()
    for g in odds["games"]:                                # FanDuel's own spread and total
        m = {k["key"]: k["outcomes"] for b in g["bookmakers"] for k in b["markets"]}
        if "spreads" in m and "totals" in m:
            f = min(m["spreads"], key=lambda o: o["point"])
            books[full.get(g["home_team"])] = (full.get(f["name"]), f["point"], m["totals"][0]["point"])
    for i, g in enumerate(sch.itertuples()):
        name = f"{g.away_team} @ {g.home_team}"
        game_of[g.away_team] = game_of[g.home_team] = name
        opp[g.away_team], opp[g.home_team] = g.home_team, g.away_team
        for d in (g.away_team, g.home_team):
            for q in ("QB", "RB", "WR", "TE"):
                td = per_game.loc[(d, q)].td
                rows.append(dict(kind="defense", game=name, team=d, pos=q, yards=round(float(allowed.yards[d, q]), 1), yards_rank=int(ranks.yards[d, q]),
                                 tds=round(float(allowed.td[d, q]), 2), tds_rank=int(ranks.td[d, q]), td_games=int((td > 0).sum()), games=len(td)))
        h, m = map(int, g.gametime.split(":"))
        if pd.isna(g.spread_line) and g.home_team not in books:
            books[g.home_team] = (g.home_team, 0, float("nan"))
        fav, spread, total = books.get(g.home_team, (g.home_team if g.spread_line > 0 else g.away_team, -abs(g.spread_line), g.total_line))
        rows.append(dict(kind="game", game=name, order=i, kickoff=f"{(h - 1) % 12 + 1}:{m:02d} {'p.m.' if h >= 12 else 'a.m.'}",
                         start=datetime.fromisoformat(f"{g.gameday} {g.gametime}").replace(tzinfo=ZoneInfo("America/New_York")).astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         favorite="Pick'em" if spread == 0 else f"{fav} {spread:g}", total=float(total) if pd.notna(total) else "TBD"))
    # one leg per player and stat
    picks = {(k, T.norm(p), m, l) for k, v in notes.get("picks", {}).items() for p, m, l in v}
    legs, ids = [], fanduel_ids(odds, T.FEED)
    for (p, team, mkt), x in s[s.eligible & (s.model >= 0.2)].groupby(["player", "team", "market"]):
        game = game_of.get(team)
        if not game or mkt == "td":
            continue
        chosen = x[[(game, T.norm(p), mkt, l) in picks for l in x.line]]
        r = (chosen if len(chosen) else x.sort_values("model", ascending=False)).iloc[0]
        need, h = int(r.line[:-1]), last10(p, team, mkt)
        hit, d, q = (h[mkt] >= need), opp[team], pos.get(p)
        vs, vs_hits, vs_games = faced(d, q, mkt, need)
        legs.append(dict(kind="leg", team=team, market=mkt, player_id=r.player_id, hits3=int(hit.tail(3).sum()), hits5=int(hit.tail(5).sum()), pos=q, defense=d,
                         allowed=round(float(allowed[mkt][d, q]), 1), allowed_rank=int(ranks[mkt][d, q]), vs=vs, vs_hits=vs_hits, vs_games=vs_games, game=game, player=p, stat=STAT[mkt], line=r.line, fd=ids.get((T.norm(p), mkt, r.line)), odds=int(r.odds), model=float(r.model),
                         implied=float(r.fd_implied), ev=float(r.ev), hits=int(hit.sum()), games=len(h),
                         trust="Stronger" if (mkt, pos.get(p)) in STRONGER else "Weaker", picked=len(chosen) > 0))
    for game in {l["game"] for l in legs}:
        mine = sorted((l for l in legs if l["game"] == game), key=lambda l: -l["ev"])
        if game not in notes.get("picks", {}):
            slip, per = [], {}
            for l in mine:
                if l["model"] >= MIN_PICK and per.get(l["player"], 0) < 2 and len(slip) < LEGS:
                    slip.append(l); per[l["player"]] = per.get(l["player"], 0) + 1
            for l in slip if len(slip) == LEGS else []:
                l["picked"] = True
    rows += sorted(legs, key=lambda l: -l["ev"])
    print_links(legs)
    save_slips(date, this, sch, [l for l in legs if l["picked"]], bool(notes_path))
    for l in legs:
        del l["market"], l["player_id"]
    # last 10 games against FanDuel's line
    main_line = {(T.norm(r.player), r.market): r.fd_line for r in pd.read_csv(R + "fd_lines.csv").itertuples()}
    for r in proj[~proj.low_volume & ~proj.player.map(T.norm).isin(gone)].itertuples():
        x = s[(s.player == r.player) & (s.market == r.stat)]
        line = main_line.get((T.norm(r.player), r.stat))
        if line is None and len(x):
            line = int(x.iloc[(x.fd_implied - 0.525).abs().argsort().iloc[0]].line[:-1]) - 0.5
        h = last10(r.player, r.team, r.stat)
        if line is None or r.team not in game_of or len(h) < 4:
            continue
        rows.append(dict(kind="line", game=game_of[r.team], player=r.player, team=r.team, stat=STAT[r.stat], fd_line=float(line),
                         model_line=int(r.model_5050), overs=int((h[r.stat] > line).sum()), games=len(h),
                         log="|".join(f"{'' if k.season == year else str(k.season) + ' '}Wk {k.week} vs {k.opponent_team}:{int(getattr(k, r.stat) or 0)}"
                                      for k in h.itertuples())))
    for game, lines in notes.get("notes", {}).items():
        rows += [dict(kind="note", game=game, text=t) for t in lines]
    # graded track record, if any
    rec = dict(kind="record", legs=0)
    if os.path.exists("results/graded.csv"):
        d = pd.read_csv("results/graded.csv")
        d = d[d.eligible & d.hit.notna()]
        if len(d):
            rec = dict(kind="record", legs=len(d), players=int(d[["date", "player"]].drop_duplicates().shape[0]),
                       said=float(d.model.mean()), hit=float(d.hit.mean()), roi=float(d.units.mean()))
    if os.path.exists("results/slips_graded.csv"):
        d = pd.read_csv("results/slips_graded.csv")
        d = d[d.result != "void"]
        if len(d):
            rec.update(slips=len(d), slips_won=int((d.result == "won").sum()), slips_expected=round(float(d.model.sum()), 1),
                       slips_close=int((d.hits == d.legs - 1).sum()))
    pulled = datetime.fromisoformat(odds["fetched_at"]).astimezone(ZoneInfo("America/New_York"))
    rec.update(slate=f"{ROUND.get(sch.game_type.iloc[0], f'Week {int(sch.week.iloc[0])}')} {datetime.fromisoformat(date):%A}, {datetime.fromisoformat(date):%b} {int(date[8:])}",
               pulled=f"{pulled.hour % 12 or 12}:{pulled:%M} {'p.m.' if pulled.hour >= 12 else 'a.m.'} ET")
    rows.append(rec)
    json.dump({"rows": rows, "meta": [{"label": "Prices", "value": f"FanDuel, pulled {rec['pulled']} on {date}"},
                                      {"label": "Model", "value": "tsunami_nfl.py v0.4"},
                                      {"label": "report.py", "value": open(__file__).read(), "type": "code", "lang": "python"}]},
              open(out, "w"), allow_nan=False)
    print(out, pd.Series([r["kind"] for r in rows]).value_counts().to_dict())


if __name__ == "__main__":
    main(*sys.argv[1:])
