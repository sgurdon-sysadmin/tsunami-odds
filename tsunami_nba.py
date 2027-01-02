"""Tsunami Bets NBA model v0.2 (EXPERIMENTAL). Scores FanDuel "X+" alternate lines.
  python tsunami_nba.py score odds/nba_latest.json   -> results/nba/latest/scored.csv + results/nba/legs_DATE.csv
  python tsunami_nba.py grade                        -> results/nba/graded.csv + summary.md
  python tsunami_nba.py backtest                     -> chances vs what happened this season (never used in the fit)
Method: weighted average of the last 20 games x opponent factor, then P(stat >= X) from how far past players landed
from their projection, then a per-stat correction. Distribution and correction come only from finished seasons.
Injuries are NOT in the probabilities. Data: ESPN box scores via sportsdataverse, updated nightly.
"""
import glob, json, math, os, re, sys, unicodedata, urllib.request
from datetime import date as Date, datetime
import numpy as np, pandas as pd

BASE = {"pts": "points", "reb": "rebounds", "ast": "assists", "3pm": "three_point_field_goals_made"}
COMBO = {"pr": ["pts", "reb"], "pa": ["pts", "ast"], "ra": ["reb", "ast"], "pra": ["pts", "reb", "ast"]}
STATS = list(BASE) + list(COMBO)
FEED = {"player_points": "pts", "player_rebounds": "reb", "player_assists": "ast", "player_threes": "3pm", "player_points_rebounds": "pr",
        "player_points_assists": "pa", "player_rebounds_assists": "ra", "player_points_rebounds_assists": "pra"}
DECAY, WINDOW, MIN_G = 0.93, 20, 8
C = {"pts": 2, "reb": 1, "ast": 1, "3pm": .5, "pr": 2, "pa": 2, "ra": 1, "pra": 3}
RUNGS = (.5, .75, 1.0, 1.25, 1.5, 1.8)     # lines tested, as a share of the projection
URL = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_player_boxscores/player_box_{}.parquet"
OUT = "results/nba"


def imp(o): return 100 / (o + 100) if o > 0 else -o / (100 - o)
def dec(o): return 1 + o / 100 if o > 0 else 1 - 100 / o
def logit(x): return np.log(x / (1 - x))


def norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", s))


def load(year):
    """Three seasons of box scores ending with `year` (season end year)."""
    out = []
    for y in (year - 2, year - 1, year):
        p = f"player_box_{y}.parquet"
        if not os.path.exists(p):
            urllib.request.urlretrieve(URL.format(y), p)
        out.append(pd.read_parquet(p))
    d = pd.concat(out)
    d["min"] = pd.to_numeric(d.minutes, errors="coerce")
    d = d[d.season_type.isin([2, 3]) & (d["min"] > 0)].copy()
    for k, c in BASE.items():
        d[k] = pd.to_numeric(d[c], errors="coerce").fillna(0)
    for k, p in COMBO.items():
        d[k] = d[p].sum(axis=1)
    d["date"] = d.game_date.astype(str).str[:10]
    return d.sort_values(["date", "game_id"])


def season_of(day):
    y, m = int(day[:4]), int(day[5:7])
    return y + (m >= 8)


def opp_table(d):
    return d.groupby(["season", "date", "game_id", "opponent_team_abbreviation"])[STATS].sum().reset_index().rename(columns={"opponent_team_abbreviation": "opp"})


def opp_factors(t, season, opp, day, cache={}):
    if (opp, day) not in cache:
        p = t[(t.season == season) & (t.date < day)]; o = p[p.opp == opp]; n = len(o)
        r = o[STATS].mean() / p[STATS].mean() if n >= 5 else None
        cache[opp, day] = {s: float(np.clip((n * r[s] + 15) / (n + 15), .85, 1.15)) if n >= 5 else 1.0 for s in STATS}
    return cache[opp, day]


def predict(h, fac):
    """h = prior games, oldest first: minutes then STATS. Games under half his usual minutes are dropped."""
    h = h[-WINDOW - 10:]
    h = h[h[:, 0] >= .5 * np.median(h[-WINDOW:, 0])][-WINDOW:]
    if len(h) < MIN_G:
        return None
    w = DECAY ** np.arange(len(h))[::-1]; w /= w.sum()
    return {s: float((h[:, i + 1] * w).sum()) * fac[s] for i, s in enumerate(STATS)}


def history(d):
    """Projection and result for every past player-game (players with 15+ typical minutes)."""
    t, rows = opp_table(d), []
    for _, g in d.groupby("athlete_id"):
        a = g[["min"] + STATS].to_numpy(float); meta = g[["season", "date", "opponent_team_abbreviation"]].to_numpy()
        for i in range(MIN_G, len(a)):
            if np.median(a[max(0, i - WINDOW):i, 0]) < 15: continue
            p = predict(a[:i], opp_factors(t, meta[i][0], meta[i][2], meta[i][1]))
            if p: rows.append([meta[i][0]] + [p[s] for s in STATS] + list(a[i, 1:]))
    return pd.DataFrame(rows, columns=["season"] + ["p_" + s for s in STATS] + ["a_" + s for s in STATS])


class Dist:
    def __init__(self, p):
        self.q, self.r = {}, {}
        for s in STATS:
            mu, act = p["p_" + s].to_numpy(), p["a_" + s].to_numpy()
            self.q[s] = np.quantile(mu, [.2, .4, .6, .8]); b = np.searchsorted(self.q[s], mu)
            for k in range(5):
                self.r[s, k] = np.sort((act[b == k] + C[s]) / (mu[b == k] + C[s]))

    def over(self, s, mu, x):      # P(stat >= x)
        r = self.r[s, int(np.searchsorted(self.q[s], mu))]
        return 1 - np.searchsorted(r, (x - .5 + C[s]) / (mu + C[s])) / len(r)


def rungs(D, p, s):
    P, Y = [], []
    for mu, a in zip(p["p_" + s], p["a_" + s]):
        for x in sorted({max(1, round(mu * k)) for k in RUNGS}):
            P.append(D.over(s, mu, x)); Y.append(a >= x)
    return np.clip(P, .01, .99), np.array(Y, float)


def fix(co, p): return 1 / (1 + np.exp(-(co[0] + co[1] * logit(np.clip(p, .01, .99)))))


def fit(p, season):
    """Correction learned on last season using the season before; distribution from both."""
    from scipy.optimize import minimize
    first, last, co = p[p.season == season - 2], p[p.season == season - 1], {}
    D = Dist(first)
    for s in STATS:
        P, Y = rungs(D, last, s)
        def loss(t):
            q = np.clip(fix(t, P), 1e-6, 1 - 1e-6); return -(Y * np.log(q) + (1 - Y) * np.log(1 - q)).mean()
        co[s] = list(minimize(loss, [0, 1], method="Nelder-Mead").x)
    return Dist(pd.concat([first, last])), co


def backtest():
    y = season_of(str(Date.today())); p = history(load(y)); D, co = fit(p, y); te = p[p.season == y]
    print(f"{y} season to date: {len(te)} player-games\nchance given -> how often it hit")
    for s in STATS:
        P, Y = rungs(D, te, s); P = fix(co[s], P); base = np.mean((P - Y) ** 2); out = []
        for lo, hi in ((.05, .15), (.15, .25), (.25, .35), (.35, .5), (.5, .7), (.7, .9)):
            m = (P >= lo) & (P < hi); out.append(f"{P[m].mean():.0%}->{Y[m].mean():.0%}" if m.sum() > 200 else "-")
        q = []
        for mu in te["p_" + s]:
            q += [(te["a_" + s].mean(), x) for x in sorted({max(1, round(mu * k)) for k in RUNGS})]
        seen = {k: fix(co[s], D.over(s, *k)) for k in set(q)}; skill = 1 - base / np.mean((np.array([seen[k] for k in q]) - Y) ** 2)
        print(s.ljust(4), " | ".join(out), f"| better than a plain average by {skill:.0%}")


TEAM = {"Los Angeles Clippers": "LA Clippers"}


def score(path):
    odds = json.load(open(path)); day = odds["slate_date"]; y = season_of(day)
    d = load(y); D, co = fit(history(d), y); t = opp_table(d); d = d[d.date < day]
    abbr = d.drop_duplicates("team_display_name", keep="last").set_index("team_display_name").team_abbreviation.to_dict()
    now = d[d.season >= y - 1]; names = {}
    for pid, n in zip(now.athlete_id, now.athlete_display_name): names.setdefault(norm(n), set()).add(pid)
    rows, skip = [], []
    for g in odds["games"]:
        if not g.get("props"): continue
        away, home = (abbr[TEAM.get(g[k], g[k])] for k in ("away_team", "home_team"))
        ladder = {}
        for b in g["props"]:
            for m in b["markets"]:
                s = FEED.get(m["key"].replace("_alternate", ""))
                for o in m["outcomes"]:
                    if s and b["key"] == "fanduel" and o["name"] == "Over": ladder.setdefault(o["description"], {})[s, math.ceil(o["point"])] = o["price"]
        for player, prices in ladder.items():
            hs = [h for h in (d[d.athlete_id == i] for i in names.get(norm(player), ())) if h.team_abbreviation.iloc[-1] in (away, home)]
            if len(hs) != 1:
                skip.append(f"{player} ({'no games for either team' if not hs else 'two matches'})"); continue
            h = hs[0]; a = h[["min"] + STATS].to_numpy(float); team = h.team_abbreviation.iloc[-1]; opp = home if team == away else away
            p = predict(a, opp_factors(t, y, opp, day))
            if p is None:
                skip.append(f"{player} (under {MIN_G} usable games)"); continue
            mins = a[:, 0]; usual = np.median(mins[-WINDOW:])
            role = bool(abs(mins[-3:].mean() / mins[-WINDOW:-3].mean() - 1) > .2)
            layoff = (datetime.fromisoformat(day) - datetime.fromisoformat(h.date.iloc[-1])).days
            mid = {s: max([x for x in range(1, 90) if fix(co[s], D.over(s, p[s], x)) >= .5], default=0) for s in {k[0] for k in prices}}
            for (s, x), price in sorted(prices.items()):
                m = float(fix(co[s], D.over(s, p[s], x))); q = imp(price); v = h[s].to_numpy()
                ev = m * dec(price) - 1
                ok = price >= 100 and ev > 0 and m - q <= .20 and usual >= 15 and not role and layoff <= 14
                rows.append(dict(date=day, game=f"{away} @ {home}", player=player, team=team, market=s, line=f"{x}+", odds=price, model=round(m, 3),
                                 fd_implied=round(q, 3), edge=round(m - q, 3), ev=round(ev, 3), proj=round(p[s], 1), model_line=mid[s], hits5=int((v[-5:] >= x).sum()),
                                 hits10=int((v[-10:] >= x).sum()), hits20=int((v[-20:] >= x).sum()), min5=round(mins[-5:].mean(), 1), min20=round(mins[-20:].mean(), 1),
                                 low_minutes=bool(usual < 15), role_change=role, days_off=layoff, verify=bool(m - q > .20), player_id=int(h.athlete_id.iloc[-1]), eligible=bool(ok)))
    if skip: print("skipped:", "; ".join(skip))
    if not rows: sys.exit("no legs could be scored")
    r = pd.DataFrame(rows).sort_values("ev", ascending=False)
    os.makedirs(f"{OUT}/latest", exist_ok=True); r.to_csv(f"{OUT}/latest/scored.csv", index=False)
    f = f"{OUT}/legs_{day}.csv"          # a later pull updates prices and keeps legs FanDuel has taken down
    if os.path.exists(f): r = pd.concat([pd.read_csv(f), r]).drop_duplicates(["player_id", "market", "line"], keep="last")
    r.to_csv(f, index=False)
    print(f"{f}: {len(r)} legs, {r.player.nunique()} players, {int(r.eligible.sum())} eligible; box scores through {d.date.max()}")


def grade():
    files = sorted(glob.glob(f"{OUT}/legs_*.csv"))
    if not files: print("nothing logged"); return
    g = pd.concat([pd.read_csv(f) for f in files]); b = load(season_of(g.date.max()))
    done = set(zip(b.team_abbreviation, b.date)); g = g[[k in done for k in zip(g.team, g.date)]]
    if g.empty: print("no finished games to grade yet"); return
    b = b.rename(columns={"athlete_id": "player_id"})[["player_id", "date"] + STATS].astype({"player_id": int})
    g = g.astype({"player_id": int}).merge(b, on=["player_id", "date"], how="left")
    g["actual"] = [r[r.market] for _, r in g.iterrows()]; g = g.drop(columns=STATS)
    g["hit"] = np.where(g.actual.isna(), np.nan, g.actual >= g.line.str.rstrip("+").astype(int))
    g["units"] = np.where(g.actual.isna(), 0, np.where(g.hit == 1, g.odds.map(dec) - 1, -1))
    g.to_csv(f"{OUT}/graded.csv", index=False); g = g[g.hit.notna()]
    def line(n, x): return f"| {n} | {len(x)} | {len(x[['date', 'player_id']].drop_duplicates())} | {x.model.mean():.0%} | {x.fd_implied.mean():.0%} | {x.hit.mean():.0%} | {x.units.mean():+.0%} |"
    e = g[g.eligible]
    out = [f"# NBA results ({g.date.min()} to {g.date.max()})", "", "Legs on one player overlap, so player-games is the fairer sample size. Did not play = void.", "",
           "| Group | Legs | Player-games | Model said | FanDuel implied | Actually hit | Return per $1 |", "|---|---|---|---|---|---|---|", line("All priced legs", g)]
    if len(e): out += [line("**Eligible +EV legs**", e)] + [line(f"Eligible: {m}", x) for m, x in e.groupby("market")]
    out += grade_slips(b, done)
    open(f"{OUT}/summary.md", "w").write("\n".join(out) + "\n"); print("\n".join(out))


def grade_slips(b, done):
    """Grade the suggested slips written by report_nba.py. A slip with a player who didn't play is void."""
    files = sorted(glob.glob(f"{OUT}/slips_2*.csv"))
    d = pd.concat([pd.read_csv(f) for f in files]) if files else pd.DataFrame()
    if len(d): d = d[[k in done for k in zip(d.team, d.date)]]
    if d.empty: return []
    d = d.astype({"player_id": int}).merge(b, on=["player_id", "date"], how="left"); d["actual"] = [r[r.market] for _, r in d.iterrows()]
    d["hit"] = d.actual >= d.line.str.rstrip("+").astype(int); rows = []
    for (day, game), x in d.groupby(["date", "game"]):
        res = "void" if x.actual.isna().any() else "won" if x.hit.all() else "lost"
        rows.append(dict(date=day, game=game, legs=len(x), hits=int(x.hit.sum()), model=round(float(x.model.prod()), 4), result=res,
                         detail="; ".join(f"{a.player} {a.line} {a.market} ({'did not play' if pd.isna(a.actual) else int(a.actual)})" for a in x.itertuples())))
    r = pd.DataFrame(rows); r.to_csv(f"{OUT}/slips_graded.csv", index=False); v = r[r.result != "void"]
    if v.empty: return []
    won = v.result == "won"
    return ["", "## Suggested slips", "", "| Slips | Won | Model expected | One leg short | Legs hit | Return at the minimum price |", "|---|---|---|---|---|---|",
            f"| {len(v)} | {won.sum()} | {v.model.sum():.1f} | {(v.hits == v.legs - 1).sum()} | {v.hits.sum()} of {v.legs.sum()} | {(won / v.model - 1).mean():+.0%} |",
            "", "| Date | Game | Result | Legs (actual) |", "|---|---|---|---|"] + [f"| {a.date} | {a.game} | {a.result}, {a.hits} of {a.legs} | {a.detail} |" for a in r.sort_values("date", ascending=False).head(20).itertuples()]


def slip(legs):
    p = math.prod(l[2] for l in json.loads(legs)); print(f"joint {p:.2%} | take only at +{(1 / p - 1) * 100:.0f} or better")


if __name__ == "__main__":
    {"score": score, "grade": grade, "backtest": backtest, "slip": slip}[sys.argv[1]](*sys.argv[2:])
