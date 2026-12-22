"""Player prop projections: minutes x per-minute rate x opponent x pace, with a fitted spread for P(over line).
Everything is computed "as of" a date, using only games before it, so backtests never see the future.
"""
import json, math, itertools
from collections import Counter, defaultdict
import numpy as np, pandas as pd
from scipy import stats as sst
from table import build

STATS = ['pts', 'reb', 'ast', 'fg3m', 'stl', 'blk']
COMBOS = {'pra': ['pts', 'reb', 'ast'], 'pr': ['pts', 'reb'], 'pa': ['pts', 'ast'], 'ra': ['reb', 'ast']}
ALL = STATS + list(COMBOS)
POS = ['PG', 'SG', 'SF', 'PF', 'C']
HM = [2, 3, 5, 8]            # minutes half-life (games)
ALPHA = [0.0, 0.5, 1.0]           # strength of team minutes normalisation to 240
HR = [10, 20, 40, 80, 160]              # rate half-life (games)
KR = [0, 10, 30, 100]               # rate shrinkage toward position prior (minutes)
WO = [0.0, 0.25, 0.5, 1.0]              # opponent factor weight
WP = [0.0, 1.0]                   # pace factor weight
BETA = [0.0, 0.25, 0.5, 0.75, 1.0, 1.5]   # minutes boost per share of team minutes freed by new absences
GAM = [0.0, 0.25, 0.5, 1.0]       # per-minute rate boost per share freed
OPPK = [600, 2500]                # opponent shrinkage options (minutes faced at that position)
MIN_APPS, MIN_BASE = 5, 12.0
USE_MINREG = False
INJ_TIME = '02_00AM'              # report time used on game day (US Eastern)
INJ_MODE = 'lastgame'           # 'lastgame': out = missed team's last game injured; 'report': who is ruled out for this game (injury report)      # who gets projected (books only post lines for rotation players)

def decay(h): return 1 - 0.5 ** (1 / h)

class Data:
    def __init__(self):
        P, T = build()
        self.P, self.T = P, T
        self.A = P[P['min'] > 0].copy()                     # appearances
        self._positions()
        self._post_ewm()

    def _positions(self):
        A = self.A
        pos = {}
        cnt = A[A.startPos.isin(POS)].groupby('pid').startPos.agg(lambda s: Counter(s).most_common(1)[0][0])
        pos.update(cnt.to_dict())
        g = A.groupby('pid')
        f = pd.DataFrame({k: 36 * g[k].sum() / g['min'].sum() for k in ['ast', 'reb', 'blk']}); f['fg3a'] = 36 * g['fg3m'].sum() / g['min'].sum()
        f['blk'] *= 3
        big = g['min'].sum() > 150
        F = f[f.index.isin(cnt.index) & big]; cent = F.groupby(F.index.map(pos)).mean()
        for pid in f.index.difference(cnt.index):
            pos[pid] = ((cent - f.loc[pid]) ** 2).sum(axis=1).idxmin()
        self.pos = pos
        self.A['pos'] = self.A.pid.map(pos)
        self.P['pos'] = self.P.pid.map(pos)

    def _post_ewm(self):
        """For each appearance, EWM values *including* that game, for every half-life used."""
        A = self.A.sort_values(['pid', 'date', 'gameId']).reset_index(drop=True)
        g = A.groupby('pid')
        A['n'] = g.cumcount() + 1
        for h in sorted(set(HM) | set(HR)):
            a = decay(h)
            A[f'W{h}'] = (1 - (1 - a) ** A['n']) / a
            for c in ['min'] + STATS:
                A[f'{c}_e{h}'] = g[c].transform(lambda s: s.ewm(halflife=h, adjust=True).mean())
        for c in ['min'] + STATS:
            A[f'{c}_cum'] = g[c].cumsum()
        A['min_l5'] = g['min'].transform(lambda s: s.rolling(5, min_periods=1).mean())
        for c in STATS:
            A[f'{c}_l5'] = g[c].transform(lambda s: s.rolling(5, min_periods=1).mean())
        self.E = A

    def asof(self, keys):
        """keys: DataFrame with pid, date -> latest post-EWM row strictly before date."""
        k = keys[['pid', 'date']].copy(); k['_i'] = np.arange(len(k)); k['_d'] = pd.to_datetime(k['date'])
        E = self.E.copy(); E['_d'] = pd.to_datetime(E['date'])
        m = pd.merge_asof(k.sort_values('_d'), E.drop(columns=['date']).sort_values('_d'), on='_d', by='pid', allow_exact_matches=False)
        return m.sort_values('_i').reset_index(drop=True)

    # ---------- context as of a date ----------
    def context(self, d):
        A = self.A[self.A.date < d]
        T = self.T[self.T.date < d]
        lr = {s: A.groupby('pos')[s].sum() / A.groupby('pos')['min'].sum() for s in STATS}     # league per-minute by position
        # opponent allowed: stats by players facing team X at position p
        S = A.groupby(['opp', 'pos'])[STATS + ['min']].sum()
        opp = {}
        for (tm, p), r in S.iterrows():
            opp[(tm, p)] = {(s, K): ((r[s] + K * lr[s][p]) / (r['min'] + K)) / lr[s][p] for s in STATS for K in OPPK}
        tposs = T.groupby('team').poss.mean().to_dict(); lg = T.poss.mean()
        g = T.groupby('team'); tnet = (100 * (g.pts.sum() - g.oppPts.sum()) / g.poss.sum()).to_dict()
        lastday = T.groupby('team').date.max().to_dict()
        return dict(lr=lr, opp=opp, tposs=tposs, lg=lg, tnet=tnet, lastday=lastday)

    def candidates(self, team, d):
        """Players a team is expected to use on date d."""
        if INJ_MODE == 'pdf':
            res = self._cand_pdf(team, d)
            if res is not None: return res
        if INJ_MODE == 'report':
            G = self.P[(self.P.team == team) & (self.P.date == d)]
            if not G.empty:   # who is available for this game: everyone not ruled out (inactive, did not dress, not with team)
                out, status = [], {}
                for _, r in G.iterrows():
                    ruled = bool(r['reason']) and any(k in str(r['reason']) for k in ('INACTIVE', 'DND', 'NWT'))
                    if ruled: status[r.pid] = ('out', r['reason'], r['desc'])
                    elif (self.A.pid == r.pid).any() and (self.A[self.A.pid == r.pid].date < d).any(): out.append(r.pid); status[r.pid] = ('available', None, '')
                return out, status
        return self._cand_lastgame(team, d)

    _rep = {}
    def _cand_pdf(self, team, d):
        """Availability from the official injury report published at INJ_TIME (US Eastern) on game day d."""
        import injury as I
        if d not in self._rep:
            self._rep[d] = I.latest_before(d, d, INJ_TIME)[0]
        rep = self._rep[d]
        if rep is None: return None
        P = self.P[self.P.date < d]
        last_team = P.drop_duplicates('pid', keep='last').set_index('pid').team
        Pt = P[P.team == team]
        g10 = Pt.gameId.drop_duplicates().tolist()[-10:]
        roster = Pt[Pt.gameId.isin(g10) & (Pt['min'] > 0)].pid.unique()
        tr = rep.get(team, {})
        names = self.A.drop_duplicates('pid', keep='last').set_index('pid').name
        out, status = [], {}
        for pid in roster:
            if last_team.get(pid) != team: continue
            stt = tr.get(I.key(names.get(pid, '')))
            if stt in ('Out', 'Doubtful'): status[pid] = ('out', 'INJURY_REPORT_' + stt.upper(), stt)
            else: out.append(pid); status[pid] = ('available', None, stt or '')
        return out, status

    def _cand_lastgame(self, team, d):
        """From the team's last game before d."""
        P = self.P[(self.P.team == team) & (self.P.date < d)]
        if P.empty: return [], {}
        gids = P.gameId.drop_duplicates().tolist()
        last = P[P.gameId == gids[-1]]
        l5 = P[P.gameId.isin(gids[-5:])]
        played5 = l5[l5['min'] > 0].groupby('pid').size()
        out, status = [], {}
        for _, r in last.iterrows():
            inj = bool(r['reason']) and 'INJURY' in str(r['reason'])
            if r['min'] > 0 or (not inj and played5.get(r.pid, 0) >= 3):
                out.append(r.pid); status[r.pid] = ('available', r['reason'] if r['min'] == 0 else None, r['desc'])
            else:
                status[r.pid] = ('out' if inj else 'inactive', r['reason'], r['desc'])
        return out, status

# ---------- feature frame for a set of (pid, team, opp, home, date) ----------
def features(D, rows):
    """rows: DataFrame pid, team, opp, home, date (+ optional actuals). Returns rows with all grid columns."""
    X = D.asof(rows).copy()
    for c in ['team', 'opp', 'home', 'date']: X[c] = rows[c].values
    X['pos'] = X.pid.map(D.pos)
    X = X[X['n'].notna()].copy()
    ctx_cache = {}
    for d in X.date.unique(): ctx_cache[d] = D.context(d)
    # team minutes normalisation inputs: sum of candidates' base minutes per (team, date) for each hm
    norm, vac = {}, {}
    for (tm, d) in X[['team', 'date']].drop_duplicates().itertuples(index=False):
        cands, status = D.candidates(tm, d)
        C = D.asof(pd.DataFrame({'pid': cands, 'date': d}))
        norm[(tm, d)] = {h: np.nansum(C[f'min_e{h}'].values) for h in HM}
        outs = [p for p, st in status.items() if st[0] == 'out']
        if outs:
            O = D.asof(pd.DataFrame({'pid': outs, 'date': d}))
            recent = D.P[(D.P.team == tm) & (D.P.date < d)].gameId.drop_duplicates().tolist()[-4:-1]
            rec = set(D.P[(D.P.gameId.isin(recent)) & (D.P['min'] > 0)].pid)
            vac[(tm, d)] = float(np.nansum([m for p, m in zip(outs, O['min_e8'].values) if p in rec]))
        else: vac[(tm, d)] = 0.0
    X['f_vac'] = [vac[(t, d)] for t, d in zip(X.team, X.date)]
    shr = {}
    for (tm, d) in X[['team', 'date']].drop_duplicates().itertuples(index=False):
        cands, _ = D.candidates(tm, d)
        Pt = D.P[(D.P.team == tm) & (D.P.date < d)]
        if Pt.empty: shr[(tm, d)] = 0.0; continue
        lastg = Pt[Pt.gameId == Pt.gameId.iloc[-1]]
        played_last = set(lastg[lastg['min'] > 0].pid); avail = set(cands)
        new_out = list(played_last - avail); back = list(avail - played_last)
        Q = D.asof(pd.DataFrame({'pid': new_out + back + list(avail), 'date': d}))
        b8 = dict(zip(Q.pid, Q['min_e8'].fillna(0)))
        out_m = sum(b8.get(p, 0) for p in new_out if b8.get(p, 0) >= 10)
        back_m = sum(b8.get(p, 0) for p in back if b8.get(p, 0) >= 10)
        tot = sum(b8.get(p, 0) for p in avail) or 240.0
        shr[(tm, d)] = (out_m - back_m) / tot
    X['f_share'] = [shr[(t, d)] for t, d in zip(X.team, X.date)]
    X['f_starter'] = X['starter'].astype(float)
    X['f_b2b'] = [float(ctx_cache[d]['lastday'].get(t, '') == (pd.Timestamp(d) - pd.Timedelta(days=1)).strftime('%Y-%m-%d')) for d, t in zip(X.date, X.team)]
    X['f_margin'] = [abs((c['tnet'].get(t, 0) - c['tnet'].get(o, 0)) / 2 + (1.35 if h else -1.35)) for d, t, o, h in zip(X.date, X.team, X.opp, X.home) for c in [ctx_cache[d]]]
    for h in HM:
        S = np.array([norm[(t, d)][h] for t, d in zip(X.team, X.date)])
        for al in ALPHA:
            f = np.clip((240.0 / np.where(S > 0, S, 240.0)) ** al, 0.85, 1.25)
            X[f'pm_{h}_{al}'] = X[f'min_e{h}'] * f
    for s in STATS:
        lrv = np.array([ctx_cache[d]['lr'][s].get(p, np.nan) for d, p in zip(X.date, X.pos)])
        for h in HR:
            W = X[f'W{h}']
            for k in KR:
                X[f'r_{s}_{h}_{k}'] = (X[f'{s}_e{h}'] * W + k * lrv) / (X[f'min_e{h}'] * W + k)
        for K in OPPK:
            X[f'of_{s}_{K}'] = [ctx_cache[d]['opp'].get((o, p), {}).get((s, K), 1.0) for d, o, p in zip(X.date, X.opp, X.pos)]
        X[f'szn_{s}'] = X[f'{s}_cum'] / X['n']
    X['pf'] = [ (c['tposs'].get(t, c['lg']) * c['tposs'].get(o, c['lg']) / c['lg']) / c['tposs'].get(t, c['lg'])
               for d, t, o in zip(X.date, X.team, X.opp) for c in [ctx_cache[d]]]
    X['min_szn'] = X['min_cum'] / X['n']
    return X

def min_design(X):
    sh = X['min_e8'].values / 48.0
    return np.vstack([np.ones(len(X)), X['min_e2'], X['min_e3'], X['min_e5'], X['min_e8'], X['min_cum'] / X['n'], X['min_l5'],
                      X['f_starter'], X['f_vac'], X['f_vac'] * sh, X['f_b2b'], X['f_b2b'] * X['f_starter'], X['f_margin'] * X['f_starter']]).T.astype(float)

def lad(M, y, it=30):
    w = np.ones(len(y))
    for _ in range(it):
        sw = np.sqrt(w); beta = np.linalg.lstsq(M * sw[:, None], y * sw, rcond=None)[0]
        w = 1 / np.maximum(np.abs(y - M @ beta), 1.0)
    return beta

def pred_min(X, th):
    if th.get('minReg') is not None:
        return np.clip(min_design(X) @ np.array(th['minReg']), 0, 46)
    return np.clip(X[f"pm_{th['hm']}_{th['alpha']}"].values * (1 + th.get('beta', 0) * X['f_share'].values), 0, 46)

def predict(X, th):
    pm = pred_min(X, th)
    out = {'min': pm}
    for s in STATS:
        p = th[s]
        out[s] = pm * X[f"r_{s}_{p['hr']}_{p['kr']}"].values * X[f"of_{s}_{p['ok']}"].values ** p['wo'] * X['pf'].values ** p['wp'] * (1 + p.get('g', 0) * X['f_share'].values)
    for c, parts in COMBOS.items(): out[c] = sum(out[s] for s in parts)
    return out

def tune(X):
    """Grid search on training rows X (with actuals). Minutes first, then each stat."""
    best_m = min(((h, al) for h in HM for al in ALPHA), key=lambda t: np.mean(np.abs(X[f'pm_{t[0]}_{t[1]}'] - X['y_min'])))
    th = {'hm': best_m[0], 'alpha': best_m[1], 'minReg': None}
    e_ewm = np.mean(np.abs(X[f'pm_{best_m[0]}_{best_m[1]}'] - X['y_min']))
    if USE_MINREG:
        M = min_design(X); ok = np.isfinite(M).all(axis=1)
        beta = lad(M[ok], X['y_min'].values[ok])
        th['minReg'] = beta.tolist()
        th['minMAE'] = dict(ewm=round(float(e_ewm), 3), reg=round(float(np.mean(np.abs(pred_min(X, th) - X['y_min']))), 3))
    if X['f_share'].abs().sum() > 0:
        th['beta'] = min(BETA, key=lambda b: np.mean(np.abs(np.clip(X[f"pm_{th['hm']}_{th['alpha']}"].values * (1 + b * X['f_share'].values), 0, 46) - X['y_min'])))
    pm = pred_min(X, th)
    for s in STATS:
        y = X[f'y_{s}'].values; best = None
        for h, k, wo, ok, wp in itertools.product(HR, KR, WO, OPPK, WP):
            if wo == 0 and ok != OPPK[0]: continue
            pred = pm * X[f'r_{s}_{h}_{k}'].values * X[f'of_{s}_{ok}'].values ** wo * X['pf'].values ** wp
            e = np.mean(np.abs(pred - y))
            if best is None or e < best[0]: best = (e, dict(hr=h, kr=k, wo=wo, ok=ok, wp=wp))
        p = best[1]; base = pm * X[f"r_{s}_{p['hr']}_{p['kr']}"].values * X[f"of_{s}_{p['ok']}"].values ** p['wo'] * X['pf'].values ** p['wp']
        p['g'] = min(GAM, key=lambda g: np.mean(np.abs(base * (1 + g * X['f_share'].values) - y))) if X['f_share'].abs().sum() > 0 else 0.0
        th[s] = p
    # spread: var = a*mu + b*mu^2, fitted per stat/combo on training residuals
    pr = predict(X, th); th['disp'] = {}
    for s in ALL:
        mu = np.maximum(pr[s], 0.05); y = X[f'y_{s}'].values; r2 = (y - mu) ** 2
        M = np.vstack([mu, mu ** 2]).T
        a, b = np.linalg.lstsq(M, r2, rcond=None)[0]
        th['disp'][s] = dict(a=float(max(a, 0.5)), b=float(max(b, 0.0)))
    return th

def p_over(mu, line, a, b):
    """P(X > line) for a count with mean mu and variance a*mu + b*mu^2 (negative binomial; Poisson-like when b=0)."""
    mu = max(mu, 0.05); var = a * mu + b * mu * mu
    k = math.floor(line)
    if var <= mu * 1.0001:
        return float(sst.poisson.sf(k, mu))
    r = mu * mu / (var - mu); p = r / (r + mu)
    return float(sst.nbinom.sf(k, r, p))

def actual_rows(D, d0, d1):
    """Evaluation rows: appearances between d0 and d1 (inclusive) with enough history."""
    A = D.A[(D.A.date >= d0) & (D.A.date <= d1)]
    rows = A[['pid', 'team', 'opp', 'home', 'date', 'name', 'min'] + STATS].copy()
    X = features(D, rows.reset_index(drop=True))
    act = rows.reset_index(drop=True).loc[X.index]
    X['name'] = act['name'].values
    X['y_min'] = act['min'].values
    for s in STATS: X[f'y_{s}'] = act[s].values
    for c, parts in COMBOS.items(): X[f'y_{c}'] = sum(X[f'y_{s}'] for s in parts)
    keep = (X['n'] >= MIN_APPS) & (X['min_e8'] >= MIN_BASE)
    X = X.copy()
    return X[keep].reset_index(drop=True)
