"""Daily: tune on the last 21 days, project the slate, grade earlier projection files, refresh the results summary.
Usage: python3 project.py YYYY-MM-DD   (US Eastern slate date)
Writes nba/proj/<date>.json, nba/results/<date>.json, nba/results/summary.json
"""
import json, os, sys, glob, math
from datetime import date, timedelta, datetime, timezone
import numpy as np, pandas as pd
from scipy import stats as sst
import model as M
from model import Data, actual_rows, tune, predict, features, p_over, STATS, COMBOS, ALL
import backtest as B

TRAIN_DAYS = 21
BACKTEST = ('2026-12-15', '2026-12-21')
def dshift(d, k): return (date.fromisoformat(d) + timedelta(days=k)).isoformat()
def r(x, n=1): return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), n)

def quant(mu, a, b, q):
    mu = max(mu, 0.05); var = a * mu + b * mu * mu
    if var <= mu * 1.0001: return float(sst.poisson.ppf(q, mu))
    rr = mu * mu / (var - mu); return float(sst.nbinom.ppf(q, rr, rr / (rr + mu)))

def project(D, S):
    sched = [g for g in json.load(open('schedule.json')) if g['dateEt'] == S]
    tr = actual_rows(D, dshift(S, -TRAIN_DAYS), dshift(S, -1))
    th = tune(tr)
    rows, info = [], {}
    for g in sched:
        for tm, op, home in ((g['home'], g['away'], 1), (g['away'], g['home'], 0)):
            cands, status = D.candidates(tm, S)
            for pid in cands:
                rows.append(dict(pid=pid, team=tm, opp=op, home=home, date=S))
            for pid, st in status.items(): info[pid] = st
    players = []
    if rows:
        R = pd.DataFrame(rows)
        X = features(D, R)
        X = X[(X['n'] >= M.MIN_APPS) & (X['min_e8'] >= M.MIN_BASE)].reset_index(drop=True)
        pr = predict(X, th)
        names = D.A.drop_duplicates('pid', keep='last').set_index('pid')['name']
        for i in range(len(X)):
            pid = X.pid.iat[i]; st = info.get(pid, ('available', None, ''))
            note = ''
            if isinstance(st[1], str) and st[1] and st[0] == 'available':
                note = {'DNP': "DNP last game (coach's decision)", 'INACTIVE_COACH': "inactive last game (coach's decision)"}.get(st[1], f"did not play last game ({str(st[1]).replace('_', ' ').lower()})")
            row = dict(name=names.get(pid, str(pid)), team=X.team.iat[i], opp=X.opp.iat[i], home=int(X.home.iat[i]), pos=X.pos.iat[i],
                       projMin=r(pr['min'][i]), minSzn=r(X['min_cum'].iat[i] / X['n'].iat[i]), minL5=r(X['min_l5'].iat[i]),
                       gp=int(X['n'].iat[i]), note=note, stats={})
            for s in ALL:
                parts = COMBOS.get(s, [s]); mu = float(pr[s][i]); dp = th['disp'][s]
                row['stats'][s] = dict(proj=r(mu, 2), med=quant(mu, dp['a'], dp['b'], 0.5), lo=quant(mu, dp['a'], dp['b'], 0.25), hi=quant(mu, dp['a'], dp['b'], 0.75),
                                       szn=r(sum(X[f'szn_{p}'].iat[i] for p in parts), 2), l5=r(sum(X[f'{p}_l5'].iat[i] for p in parts), 2))
            players.append(row)
    players.sort(key=lambda p: (p['team'], -p['projMin']))
    out_players = {p: st for p, st in info.items() if st[0] == 'out'}
    nm = D.P.drop_duplicates('pid', keep='last').set_index('pid')
    outs = [dict(name=nm.at[p, 'name'], team=nm.at[p, 'team'], desc=st[2]) for p, st in out_players.items() if p in nm.index and nm.at[p, 'team'] in {g['home'] for g in sched} | {g['away'] for g in sched}]
    return dict(date=S, generatedAt=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                trainedOn=[dshift(S, -TRAIN_DAYS), dshift(S, -1)], nTrain=len(tr),
                games=sched, disp=th['disp'], params={k: v for k, v in th.items() if k != 'disp'},
                players=players, out=outs)

def grade_file(D, P):
    """Grade a stored projection file against box scores. Only players who actually played count (books void DNPs)."""
    S = P['date']; A = D.A[D.A.date == S]
    act = {(n, t): row for n, t, row in zip(A.name, A.team, A.to_dict('records'))}
    rows, dnp = [], 0
    for p in P['players']:
        a = act.get((p['name'], p['team']))
        if a is None: dnp += 1; continue
        row = dict(date=S, name=p['name'], team=p['team'], opp=p['opp'], pos=p['pos'], min=r(a['min']), projMin=p['projMin'])
        for s in ALL:
            parts = COMBOS.get(s, [s]); y = float(sum(a[x] for x in parts)); st = p['stats'][s]
            line = math.floor(st['szn']) + 0.5; po = p_over(st['proj'], line, **P['disp'][s])
            ps = p_over(st['szn'], line, **P['disp'][s])
            row[s] = dict(y=y, proj=st['proj'], szn=st['szn'], l5=st['l5'], line=line, pOver=round(po, 3),
                          pick='over' if po >= 0.5 else 'under', hit=int((y > line) == (po >= 0.5)), hitSzn=int((y > line) == (ps >= 0.5)))
        rows.append(row)
    return rows, dnp

def day_complete(D, S):
    n_sched = sum(1 for g in json.load(open('schedule.json')) if g['dateEt'] == S)
    return D.T[D.T.date == S].gameId.nunique() >= n_sched > 0

def main(S):
    os.makedirs('nba/proj', exist_ok=True); os.makedirs('nba/results', exist_ok=True)
    D = Data()
    # 1) backtest week (once)
    if not os.path.exists('nba/results/backtest.done'):
        allX = actual_rows(D, dshift(BACKTEST[0], -TRAIN_DAYS), BACKTEST[1]); d = BACKTEST[0]
        while d <= BACKTEST[1]:
            tr = allX[(allX.date >= dshift(d, -TRAIN_DAYS)) & (allX.date < d)].reset_index(drop=True)
            te = allX[allX.date == d].reset_index(drop=True)
            if len(te):
                th = tune(tr)
                json.dump(dict(date=d, source='backtest', dnp=0, params={k: v for k, v in th.items() if k != 'disp'}, rows=B.grade(te, th)), open(f'nba/results/{d}.json', 'w'))
            d = dshift(d, 1)
        open('nba/results/backtest.done', 'w').write('1')
    # 2) grade finished live days
    for fn in sorted(glob.glob('nba/proj/*.json')):
        P = json.load(open(fn)); d = P['date']
        if d >= S or os.path.exists(f'nba/results/{d}.json') or not day_complete(D, d): continue
        rows, dnp = grade_file(D, P)
        json.dump(dict(date=d, source='live', dnp=dnp, params=P['params'], rows=rows), open(f'nba/results/{d}.json', 'w'))
        print('graded', d, len(rows), 'rows')
    # 3) project the slate
    out = project(D, S)
    json.dump(out, open(f'nba/proj/{S}.json', 'w'))
    print('projected', S, len(out['players']), 'players', len(out['games']), 'games')
    # 4) summary
    days = []
    for fn in sorted(glob.glob('nba/results/2*.json')):
        R = json.load(open(fn))
        days.append(dict(date=R['date'], source=R['source'], n=len(R['rows']), dnp=R['dnp'], summary=B.summarise(R['rows']) if R['rows'] else {}))
    tot = {}
    for src in ('backtest', 'live'):
        rows = [x for fn in sorted(glob.glob('nba/results/2*.json')) for R in [json.load(open(fn))] if R['source'] == src for x in R['rows']]
        tot[src] = B.summarise(rows) if rows else None
    proj_dates = sorted(os.path.basename(f)[:-5] for f in glob.glob('nba/proj/*.json'))
    json.dump(dict(updatedAt=out['generatedAt'], latestSlate=S, projDates=proj_dates, days=days, total=tot), open('nba/results/summary.json', 'w'))

if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else (datetime.now(timezone.utc) + timedelta(hours=1)).date().isoformat())
