"""Learning layer: learns from every graded pick (hits and misses) when the base model's over/under call goes wrong.

Features known before tip-off (from the Nov 10 - Dec 21 2026 miss study):
  lp          base model's raw P(over), as log-odds
  dist        (projection - line) / projection
  l5d         (last-5 average - season average) / season average   (hot streaks fade)
  b2b, rest3  team on a back-to-back / 3+ days' rest               (b2b: players played ~1.2 min more than projected)
  dnp_prev    player didn't play his team's last game               (~1.7 min fewer than projected)
  start_rate5 share of the last 5 team games he started
  min_sd5     spread of his minutes over his last 5 team games
  projMin, hiMin (35+ projected minutes run ~1 min high), home, rel (team's average margin minus opponent's)
  one flag per prop type (steals and blocks lean under)
A logistic regression is refit every day on all graded picks so far (walk-forward checked: Polymarket main lines
57.7% -> 58.7%). Its output is a calibrated P(over), used in place of the shrunk model chance.
"""
import json, math
import numpy as np, pandas as pd

STATS = ['pts', 'reb', 'ast', 'fg3m', 'stl', 'blk', 'pra', 'pr', 'pa', 'ra']
MIN_SZN = {'pts': 5, 'reb': 2, 'ast': 1.5, 'fg3m': 0.8, 'stl': 0.6, 'blk': 0.6, 'pra': 8, 'pr': 7, 'pa': 6, 'ra': 3}
CTX = ['b2b', 'rest3', 'dnp_prev', 'rel', 'min_sd5', 'start_rate5', 'home']
FEATS = ['lp', 'dist', 'l5d', 'projMin', 'hiMin'] + CTX + [f's_{s}' for s in STATS]
lg = lambda p: math.log(min(max(p, .01), .99) / (1 - min(max(p, .01), .99)))

def context(P, T, dates_teams=None):
    """Pre-game context per (date, team, player key): rest, back-to-back, team strength gap, starter rate, minutes spread,
    whether he played the team's last game. Works for finished games and for a slate that hasn't been played yet
    (pass dates_teams = [(date, team, opp, home), ...])."""
    from injury import key
    T = T.copy(); T['margin'] = T.pts - T.oppPts; T = T.sort_values('date')
    net = {}
    for tm, g in T.groupby('team'): net[tm] = list(zip(g.date, g.margin))
    def net_before(tm, d):
        m = [x for dd, x in net.get(tm, []) if dd < d]; return sum(m) / len(m) if m else 0.0
    def last_game(tm, d):
        g = [dd for dd, _ in net.get(tm, []) if dd < d]; return max(g) if g else None
    if dates_teams is None:
        dates_teams = [(r.date, r.team, r.opp, int(r.home)) for r in T.itertuples()]
    out = {}
    P = P.sort_values('date'); byteam = {tm: g for tm, g in P.groupby('team')}
    for d, tm, op, home in dates_teams:
        lgd = last_game(tm, d)
        rest = (pd.Timestamp(d) - pd.Timestamp(lgd)).days if lgd else 3
        rel = net_before(tm, d) - net_before(op, d)
        g = byteam.get(tm)
        if g is None: continue
        prev_dates = sorted(g.date[g.date < d].unique())[-5:]
        H = g[g.date.isin(prev_dates)]
        last = prev_dates[-1] if prev_dates else None
        for k, h in H.groupby(H.name.map(key)):
            mins = h.set_index('date')['min'].reindex(prev_dates).fillna(0)
            st = h.set_index('date')['starter'].reindex(prev_dates).fillna(0)
            out[(d, tm, k)] = dict(b2b=int(rest == 1), rest3=int(rest >= 3), rel=rel, home=home,
                                   dnp_prev=int(last is not None and float(mins.get(last, 0)) == 0),
                                   start_rate5=float(st.mean()) if len(st) else 0.0, min_sd5=float(mins.std()) if len(mins) >= 3 else 0.0)
    return out

def row_features(s, p_over_raw, proj, line, szn, l5, projMin, ctx):
    f = dict(lp=lg(p_over_raw), dist=(proj - line) / max(proj, .5), l5d=(l5 - szn) / max(szn, .5),
             projMin=projMin or 0.0, hiMin=int((projMin or 0) >= 33))
    for c in CTX: f[c] = (ctx or {}).get(c, 0.0)
    for t in STATS: f[f's_{t}'] = int(s == t)
    return [f[c] for c in FEATS]

def fit(X, y, C=0.3):
    from sklearn.linear_model import LogisticRegression
    m = LogisticRegression(C=C, max_iter=3000).fit(np.asarray(X, float), np.asarray(y, int))
    return dict(features=FEATS, coef=[round(float(c), 5) for c in m.coef_[0]], intercept=round(float(m.intercept_[0]), 5), n=int(len(y)))

def predict(M, feats):
    z = M['intercept'] + sum(c * x for c, x in zip(M['coef'], feats))
    return 1 / (1 + math.exp(-z))
