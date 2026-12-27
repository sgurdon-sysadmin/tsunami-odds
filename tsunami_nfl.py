"""Tsunami Bets - NFL slip model v0.4 (Dec 26 2026). Uses only games before the slate.
project DATE | feed FILE | score DATE prices.json | log DATE | grade | slip '[["label", odds, p], ...]'
Projection = weighted mean of last 10 games x opponent factor x game-script factor.
P(stat >= X) = spread of actual/predicted ratios by stat, position and projection level.
v0.4: covers playoff games (this season's only, so regular-season numbers are unchanged) and grades whole slips.
v0.3: adds pass attempts, completions, pass TDs, pass+rush yards, carries and rush+rec yards. Older markets: same math as v0.2.2.
Injuries never change probabilities; OUT/Doubtful players are dropped."""
import glob, json, math, os, re, sys, unicodedata
import numpy as np
import pandas as pd
import nflreadpy as nfl

STATS = {"passing_yards": ["QB"], "rushing_yards": ["QB", "RB"],
         "receiving_yards": ["RB", "WR", "TE"], "receptions": ["RB", "WR", "TE"],
         "attempts": ["QB"], "completions": ["QB"], "passing_tds": ["QB"], "pass_rush_yards": ["QB"],
         "carries": ["RB"], "rush_rec_yards": ["RB"]}
ALL = list(STATS) + ["tds"]
DECAY, WINDOW, MIN_GAMES = 0.85, 10, 4
RZ = ["rz_carries", "i5_carries", "rz_targets"]
TD_COEFS = {"ew_tds": 0.2107, "ew_rz_carries": 0.1108, "ew_i5_carries": 0.0591, "ew_rz_targets": 0.2504}
TD_SHRINK = 0.9
MAIN = {"QB": "passing_yards", "RB": "rushing_yards", "WR": "receiving_yards", "TE": "receiving_yards"}
STARTER_MIN = {"passing_yards": 150, "rushing_yards": 40, "receiving_yards": 35, "receptions": 3,
               "attempts": 22, "completions": 14, "passing_tds": 0.8, "pass_rush_yards": 160, "carries": 9, "rush_rec_yards": 50}
LADDER = {"passing_yards": range(150, 376, 25), "rushing_yards": range(20, 151, 10),
          "receiving_yards": range(20, 151, 10), "receptions": range(2, 13),
          "attempts": range(20, 51, 5), "completions": range(12, 34, 2), "passing_tds": range(1, 5),
          "pass_rush_yards": range(175, 401, 25), "carries": range(8, 27, 2), "rush_rec_yards": range(30, 181, 10)}
C = {"passing_yards": 20, "rushing_yards": 8, "receiving_yards": 8, "receptions": 1,
     "attempts": 3, "completions": 2, "passing_tds": 1, "pass_rush_yards": 20, "carries": 2, "rush_rec_yards": 8}
SQRT_SCRIPT = {"receptions", "attempts", "completions", "carries"}  # volume moves less than points
FEED = {"player_reception_yds": "receiving_yards", "player_receptions": "receptions",
        "player_rush_yds": "rushing_yards", "player_pass_yds": "passing_yards",
        "player_pass_attempts": "attempts", "player_pass_completions": "completions", "player_pass_tds": "passing_tds",
        "player_pass_rush_yds": "pass_rush_yards", "player_rush_attempts": "carries", "player_rush_reception_yds": "rush_rec_yards"}
OVERLAP = {"rush_rec_yards": ["rushing_yards", "receiving_yards"], "pass_rush_yards": ["passing_yards"]}  # nearly the same bet


def combos(ps):
    ps["rush_rec_yards"] = ps.rushing_yards.fillna(0) + ps.receiving_yards.fillna(0)
    ps["pass_rush_yards"] = ps.passing_yards.fillna(0) + ps.rushing_yards.fillna(0)
    return ps


def data(year):
    seasons = [year - 2, year - 1, year]
    ps = nfl.load_player_stats(seasons).to_pandas()
    ps = ps[((ps.season_type == "REG") | (ps.season == year)) & ps.player_id.notna()].copy()
    ps["tds"] = ps.rushing_tds.fillna(0) + ps.receiving_tds.fillna(0)
    ps["gkey"] = ps.season * 100 + ps.week
    ps = combos(ps)
    sch = nfl.load_schedules(seasons).to_pandas()
    rows = []
    for _, g in sch[(sch.game_type == "REG") | (sch.season == year)].iterrows():
        for team, opp, sign, pts in ((g.home_team, g.away_team, 1, g.home_score), (g.away_team, g.home_team, -1, g.away_score)):
            imp = np.nan
            if pd.notna(g.total_line) and pd.notna(g.spread_line):
                imp = g.total_line / 2 + sign * g.spread_line / 2
            rows.append(dict(season=g.season, week=g.week, team=team, opp=opp, implied=imp, points=pts, gameday=g.gameday))
    games = pd.DataFrame(rows)
    games["gkey"] = games.season * 100 + games.week
    pbp = nfl.load_pbp(seasons).to_pandas()
    pbp = pbp[((pbp.season_type == "REG") | (pbp.season == year)) & (pbp.two_point_attempt != 1)]
    ru = pbp[pbp.play_type == "run"].dropna(subset=["rusher_player_id"])
    rc = pbp[pbp.play_type == "pass"].dropna(subset=["receiver_player_id"])
    r = ru.assign(rz=ru.yardline_100 <= 20, i5=ru.yardline_100 <= 5).groupby(["season", "week", "rusher_player_id"]).agg(
        rz_carries=("rz", "sum"), i5_carries=("i5", "sum"))
    t = rc.assign(rz=rc.yardline_100 <= 20).groupby(["season", "week", "receiver_player_id"]).agg(rz_targets=("rz", "sum"))
    r.index.names = t.index.names = ["season", "week", "player_id"]
    ps = ps.merge(r.join(t, how="outer").fillna(0).reset_index(), on=["season", "week", "player_id"], how="left")
    ps[RZ] = ps[RZ].fillna(0)
    return ps, games


def ew(vals):
    v = np.asarray(vals, float)[-WINDOW:]
    w = DECAY ** np.arange(len(v))[::-1]
    return float((v * w).sum() / w.sum())


def usage(h):
    return h.attempts.fillna(0) + h.carries.fillna(0) + h.targets.fillna(0)


def build(ps, games, keys):
    ps = ps.sort_values("gkey")
    allowed = ps.groupby(["opponent_team", "gkey", "position"])[ALL].sum().reset_index()
    league = allowed.groupby(["gkey", "position"])[ALL].mean().reset_index()
    team_pts = games.dropna(subset=["points"]).sort_values("gkey")
    by_player = {pid: d for pid, d in ps.groupby("player_id")}
    out = []
    for _, r in ps[ps.gkey.isin(keys)].iterrows():
        h = by_player[r.player_id]
        h = h[h.gkey < r.gkey]
        u = usage(h)
        med = u.tail(WINDOW).median() if len(u) else 0
        if med > 0:
            h = h[u >= 0.35 * med]  # drop games he left early
        g = games[(games.team == r.team) & (games.gkey == r.gkey)]
        if len(h) < MIN_GAMES or g.empty:
            continue
        g = g.iloc[0]
        tp = team_pts[(team_pts.team == r.team) & (team_pts.gkey < r.gkey)].points.values
        script = 1.0
        if pd.notna(g.implied) and len(tp) >= 3:
            script = np.clip(np.sqrt(g.implied / max(ew(tp), 10)), 0.8, 1.25)
        rec = dict(player_id=r.player_id, name=r.player_display_name, pos=r.position, team=r.team, opp=r.opponent_team,
                   season=r.season, week=r.week, gkey=r.gkey, script=script)
        for c in RZ + ["tds"]:
            rec[f"ew_{c}"] = ew(h[c].fillna(0).values)
        dp = allowed[(allowed.opponent_team == r.opponent_team) & (allowed.gkey < r.gkey) & (allowed.position == r.position)].tail(WINDOW)
        lp = league[(league.gkey < r.gkey) & (league.position == r.position)].tail(WINDOW * 2)
        for s in ALL:
            if s != "tds" and r.position not in STATS[s]:
                continue
            f = 1.0
            if len(dp) >= 3 and lp[s].mean() > 0:
                n = len(dp)
                f = np.clip((n * ew(dp[s].values) / lp[s].mean() + 6) / (n + 6), 0.75, 1.3)
            sf = script ** 2 if s == "tds" else np.sqrt(script) if s in SQRT_SCRIPT else script
            rec[f"pred_{s}"] = ew(h[s].fillna(0).values) * f * sf
            rec[f"act_{s}"] = r[s] if pd.notna(r[s]) else 0.0
            rec[f"dfac_{s}"] = f
        out.append(rec)
    return pd.DataFrame(out)


class Dist:
    def __init__(self, pred):
        self.r, self.q = {}, {}
        for s, poss in STATS.items():
            for pos in poss:
                d = pred[pred.pos == pos].dropna(subset=[f"pred_{s}"])
                mu = d[f"pred_{s}"].values
                q = self.q[s, pos] = np.quantile(mu, [1 / 3, 2 / 3])
                ratio, b = (d[f"act_{s}"].values + C[s]) / (mu + C[s]), np.searchsorted(q, mu)
                for k in range(3):
                    self.r[s, pos, k] = np.sort(ratio[b == k])

    def p(self, s, pos, mu, line):  # whole numbers: "X or more" starts at X - 0.5
        r = self.r[s, pos, int(np.searchsorted(self.q[s, pos], mu))]
        return 1 - np.searchsorted(r, (line - 0.5 + C[s]) / (mu + C[s])) / len(r)


def imp(o): return 100 / (o + 100) if o > 0 else -o / (100 - o)
def dec(o): return 1 + o / 100 if o > 0 else 1 - 100 / o
def fair(p): return round(100 * (1 - p) / p) if p < .5 else round(-100 * p / (1 - p))


def norm(s):  # "Marvin Harrison Jr." and "Marvin Harrison" match
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().replace("-", " ")
    s = re.sub(r"[^a-z ]", "", s)
    return " ".join(w for w in s.split() if w not in ("jr", "sr", "ii", "iii", "iv", "v"))


def project(date):
    year = int(date[:4]) - (int(date[5:7]) <= 2)
    ps, games = data(year)
    slate = games[games.gameday == date]
    if slate.empty:
        print("NO GAMES ON", date); return
    gkey, week = int(slate.gkey.iloc[0]), int(slate.week.iloc[0])
    hist = ps[ps.gkey < gkey]
    last_team = hist.sort_values("gkey").groupby("player_id").team.last()
    rows = []
    for _, g in slate.iterrows():
        th = hist[(hist.team == g.team) & (hist.season == year)]
        cand = th[th.gkey.isin(sorted(th.gkey.unique())[-3:]) & th.position.isin(list(MAIN))]
        for pid, d in cand.groupby("player_id"):
            if last_team.get(pid) == g.team:  # skip traded/released
                r = d.iloc[-1].copy()
                r["gkey"], r["week"], r["season"], r["opponent_team"] = gkey, week, year, g.opp
                rows.append(r)
    pred = build(pd.concat([hist, pd.DataFrame(rows)]), games, {gkey})
    f = f"train_{gkey}.parquet"
    if not os.path.exists(f):  # last season + this season's earlier weeks
        build(hist, games, set(range((year - 1) * 100 + 1, (year - 1) * 100 + 19)) | set(range(year * 100 + 1, gkey))).to_parquet(f)
    dist = Dist(pd.read_parquet(f))
    pred["lam_td"] = sum(pred[k] * v for k, v in TD_COEFS.items()) * pred.script ** 2 * pred.dfac_tds * TD_SHRINK
    try:
        inj = nfl.load_injuries([year]).to_pandas()
        inj = inj[(inj.week == week) & inj.team.isin(slate.team)]
        inj[["team", "full_name", "position", "report_status", "report_primary_injury"]].to_csv("injuries.csv", index=False)
        pred = pred.merge(inj[["gsis_id", "report_status"]].rename(columns={"gsis_id": "player_id"}), on="player_id", how="left")
    except Exception as e:
        pred["report_status"] = None; print("injury report unavailable:", e)
    pred = pred[~pred.report_status.isin(["Out", "Doubtful"])]
    backup, keep = {t: True for t in pred.team.unique()}, []
    for team, d in pred[pred.pos == "QB"].groupby("team"):  # one QB per team: most attempts in last 3 games
        th = hist[(hist.team == team) & (hist.position == "QB")]
        order = th[th.gkey.isin(sorted(th.gkey.unique())[-3:])].groupby("player_id").attempts.sum().sort_values(ascending=False).index
        pid = [p for p in order if p in set(d.player_id)][0]
        a = hist[hist.player_id == pid].sort_values("gkey").attempts.fillna(0)
        backup[team] = bool((a >= 15).sum() < 4 or a.tail(3).mean() < 15)
        keep.append(pid)
    pred = pred[(pred.pos != "QB") | pred.player_id.isin(keep)]
    out, lad = [], []
    for _, r in pred.iterrows():
        h = hist[hist.player_id == r.player_id].sort_values("gkey")
        u, s = usage(h), MAIN[r.pos]
        mu, rc = r[f"pred_{s}"], r.get("pred_receptions")
        l5 = lambda c: ", ".join(str(int(x)) for x in h[c].fillna(0).tail(5))
        out.append(dict(team=r.team, opp=r.opp, player=r["name"], pos=r.pos, status=r.report_status,
                        implied_team_pts=slate[slate.team == r.team].implied.iloc[0], stat=s, model_avg=round(mu, 1),
                        model_5050=next(L for L in range(451) if dist.p(s, r.pos, mu, L) < 0.5), last5=l5(s),
                        rec_avg=round(rc, 1) if pd.notna(rc) else None, last5_rec=l5("receptions") if r.pos != "QB" else "",
                        matchup_pct=round((r[f"dfac_{s}"] - 1) * 100), rz_targets=round(r.ew_rz_targets, 1), rz_carries=round(r.ew_rz_carries, 1),
                        anytime_td=round(1 - math.exp(-r.lam_td), 3) if r.pos != "QB" else None, low_volume=mu < STARTER_MIN[s],
                        role_change=len(u) >= 4 and u.tail(2).mean() > 1.75 * u.iloc[:-2].tail(8).mean(), backup_qb=backup[r.team]))
        for st, lines in LADDER.items():
            m = r.get(f"pred_{st}")
            if pd.notna(m) and m >= STARTER_MIN[st] * 0.5:
                for L in lines:
                    p = dist.p(st, r.pos, m, L)
                    if 0.05 <= p <= 0.95:
                        lad.append(dict(player=r["name"], team=r.team, market=st, line=f"{L}+", model_p=round(p, 3), fair_odds=fair(p)))
    out = pd.DataFrame(out).sort_values(["team", "pos"])
    out.to_csv("projections.csv", index=False)
    pd.DataFrame(lad).to_csv("ladders.csv", index=False)
    pred.to_parquet("pred.parquet")
    print(out.to_string(index=False))


def feed(path):
    """Odds snapshot -> prices.json (FanDuel overs) + fd_lines.csv (main over/under lines with no-vig over %)."""
    prices, main = {}, {}
    for g in json.load(open(path))["games"]:
        for b in g.get("props", []):
            if b["key"] != "fanduel":
                continue
            for m in b["markets"]:
                mkt = FEED.get(m["key"].replace("_alternate", ""))
                for o in m["outcomes"]:
                    if m["key"] == "player_anytime_td" and o["name"] == "Yes":
                        prices.setdefault(o["description"], {}).setdefault("td", {})["1"] = o["price"]
                    elif mkt and o["name"] == "Over":
                        prices.setdefault(o["description"], {}).setdefault(mkt, {})[str(math.ceil(o["point"]))] = o["price"]
                    if m["key"] in FEED and o["name"] in ("Over", "Under"):
                        main.setdefault((o["description"], mkt, o["point"]), {})[o["name"]] = o["price"]
    rows = [(p, k, pt, v["Over"], v["Under"], round(imp(v["Over"]) / (imp(v["Over"]) + imp(v["Under"])), 3))
            for (p, k, pt), v in main.items() if len(v) == 2]
    pd.DataFrame(rows, columns=["player", "market", "fd_line", "over", "under", "novig_over"]).to_csv("fd_lines.csv", index=False)
    json.dump(prices, open("prices.json", "w"), indent=1)
    print(f"prices.json: {len(prices)} players, {sum(len(l) for p in prices.values() for l in p.values())} prices")


def score(date, path):
    pred, proj = pd.read_parquet("pred.parquet"), pd.read_csv("projections.csv")
    dist = Dist(pd.read_parquet(f"train_{int(pred.gkey.iloc[0])}.parquet"))
    keys, rows, skipped = pred["name"].map(norm), [], []
    for player, markets in json.load(open(path)).items():
        name, _, team = player.partition("|")
        r = pred[(keys == norm(name)) & ((pred.team == team) if team else True)]
        if len(r) != 1:
            skipped.append(player if r.empty else player + " (AMBIGUOUS, add |TEAM)"); continue
        r = r.iloc[0]
        fl = proj[(proj.player == r["name"]) & (proj.team == r.team)].iloc[0]
        for mkt, ladder in markets.items():
            for line, odds in ladder.items():
                L = int(float(line))
                if mkt == "td":
                    if r.pos == "QB": continue
                    p = 1 - math.exp(-r.lam_td) * sum(r.lam_td ** k / math.factorial(k) for k in range(L))
                else:
                    mu = r.get(f"pred_{mkt}")
                    if pd.isna(mu): continue
                    p = dist.p(mkt, r.pos, mu, L)
                rows.append(dict(player=r["name"], team=r.team, market=mkt, line=f"{L}+", odds=int(odds), model=round(p, 3),
                                 fd_implied=round(imp(odds), 3), edge=round(p - imp(odds), 3), ev=round(p * dec(odds) - 1, 3),
                                 qb_rush=r.pos == "QB" and mkt == "rushing_yards", low_volume=bool(fl.low_volume), role_change=bool(fl.role_change),
                                 player_id=r.player_id, gkey=int(r.gkey)))
    d = pd.DataFrame(rows)
    d["eligible"] = (d.odds >= 100) & d.model.between(0.10, 0.90) & (d.ev > 0) & ~d.low_volume & ~d.role_change & ~d.qb_rush
    base = set(zip(d.player_id[d.eligible], d.market[d.eligible]))
    d["eligible"] = [e and not any((i, b) in base for b in OVERLAP.get(m, [])) for e, i, m in zip(d.eligible, d.player_id, d.market)]
    d.to_csv("scored.csv", index=False)
    show = d.drop(columns=["player_id", "gkey"])
    ok = show[(d.odds >= 100) & d.model.between(0.10, 0.90) & ~d.low_volume & ~d.role_change & ~d.qb_rush]
    print("no model row:", ", ".join(skipped) or "none")
    print("TOP PLUS-MONEY LEGS (slip-eligible only if ev > 0):")
    print(ok.sort_values("ev", ascending=False).head(25).to_string(index=False))
    print("\nOVERPRICED (model well below FanDuel):")
    print(show[d.model.between(0.05, 0.95)].sort_values("ev").head(10).to_string(index=False))


def log(date):
    """Save every scored leg for grading. A later pull the same day updates prices and keeps legs FanDuel has since taken down."""
    os.makedirs("results", exist_ok=True)
    f, new = f"results/legs_{date}.csv", pd.read_csv("scored.csv")
    new.insert(0, "date", date)
    if os.path.exists(f):
        old = pd.read_csv(f)
        k = ["player_id", "market", "line"]
        new = pd.concat([old, new]).drop_duplicates(k, keep="last")
    new.to_csv(f, index=False)
    print(f, len(new), "legs,", int(new.eligible.sum()), "eligible")


def grade():
    """Grade every logged leg whose game has final stats. No stat line = void (did not play)."""
    files = sorted(glob.glob("results/legs_*.csv"))
    if not files:
        print("nothing logged"); return
    d = pd.concat([pd.read_csv(f) for f in files])
    ps = nfl.load_player_stats(sorted({int(k) // 100 for k in d.gkey})).to_pandas()
    ps["gkey"] = ps.season * 100 + ps.week
    ps = combos(ps)
    ps["td"] = ps.rushing_tds.fillna(0) + ps.receiving_tds.fillna(0)
    done = set(zip(ps.team, ps.gkey))
    d = d[[(t, k) in done for t, k in zip(d.team, d.gkey)]]
    if d.empty:
        print("no finished games to grade yet"); return
    d = d.merge(ps[["player_id", "gkey", "td"] + list(STATS)], on=["player_id", "gkey"], how="left")
    d["actual"] = [r[r.market] for _, r in d.iterrows()]
    d = d.drop(columns=["td"] + list(STATS))
    d["hit"] = np.where(d.actual.isna(), np.nan, d.actual >= d.line.str.rstrip("+").astype(int))
    d["units"] = np.where(d.actual.isna(), 0, np.where(d.hit == 1, d.odds.map(dec) - 1, -1))
    d.to_csv("results/graded.csv", index=False)
    d = d[d.hit.notna()]
    def line(name, x):
        return f"| {name} | {len(x)} | {x[['date', 'player']].drop_duplicates().shape[0]} | {x.model.mean():.0%} | {x.fd_implied.mean():.0%} | {x.hit.mean():.0%} | {x.units.mean():+.0%} |"
    e = d[d.eligible]
    out = [f"# Results ({d.date.min()} to {d.date.max()})", "",
           "Legs on the same player overlap, so the number of players is the fairer sample size.", "",
           "| Group | Legs | Player-games | Model said | FanDuel implied | Actually hit | Return per $1 |", "|---|---|---|---|---|---|---|",
           line("All priced legs", d)]
    if len(e):
        out.append(line("**Eligible +EV legs**", e))
        out += [line(f"Eligible: {m}", x) for m, x in e.groupby("market")]
    out += grade_slips(ps)
    open("results/summary.md", "w").write("\n".join(out) + "\n")
    print("\n".join(out))


def grade_slips(ps):
    """Grade results/slips_*.csv (written by report.py). A slip with a player who didn't play is void."""
    files = sorted(glob.glob("results/slips_*.csv"))
    d = pd.concat([pd.read_csv(f) for f in files]) if files else pd.DataFrame()
    if d.empty:
        return []
    done = set(zip(ps.team, ps.gkey))
    d = d[[(t, k) in done for t, k in zip(d.team, d.gkey)]]
    if d.empty:
        return []
    d = d.merge(ps[["player_id", "gkey"] + list(STATS)], on=["player_id", "gkey"], how="left")
    d["actual"] = [r[r.market] for _, r in d.iterrows()]
    d["hit"] = np.where(d.actual.isna(), np.nan, d.actual >= d.line.str.rstrip("+").astype(int))
    out = []
    for (date, game), x in d.groupby(["date", "game"]):
        void, hits = bool(x.actual.isna().any()), int((x.hit == 1).sum())
        out.append(dict(date=date, game=game, legs=len(x), hits=hits, model=round(float(x.model.prod()), 4),
                        result="void" if void else "won" if hits == len(x) else "lost",
                        detail="; ".join(f"{a.player} {a.line} {a.market} ({'did not play' if pd.isna(a.actual) else int(a.actual)})" for a in x.itertuples())))
    out = pd.DataFrame(out)
    out.to_csv("results/slips_graded.csv", index=False)
    v = out[out.result != "void"]
    if v.empty:
        return []
    won = v.result == "won"
    lines = ["", "## Suggested slips", "", "| Slips | Won | Model expected | One leg short | Legs hit | Return at the minimum price |", "|---|---|---|---|---|---|",
             f"| {len(v)} | {won.sum()} | {v.model.sum():.1f} | {(v.hits == v.legs - 1).sum()} | {v.hits.sum()} of {v.legs.sum()} | {(won / v.model - 1).mean():+.0%} |",
             "", "| Date | Game | Result | Legs (actual) |", "|---|---|---|---|"]
    return lines + [f"| {a.date} | {a.game} | {a.result}, {a.hits} of {a.legs} | {a.detail} |" for a in out.sort_values("date", ascending=False).head(20).itertuples()]


def slip(legs):
    p, straight = math.prod(l[2] for l in legs), math.prod(dec(l[1]) for l in legs)
    print(f"joint {p:.2%} | take only at +{(1 / p - 1) * 100:.0f} or better | straight-parlay price +{(straight - 1) * 100:.0f}")


if __name__ == "__main__":
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == "slip": slip(json.loads(a[0]))
    else: {"project": project, "feed": feed, "score": score, "log": log, "grade": grade}[cmd](*a)
