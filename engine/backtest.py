"""Walk-forward backtest: for each day, tune on the previous TRAIN_DAYS of games only, project that day, grade it."""
import json, sys, math
from datetime import date, timedelta
import numpy as np, pandas as pd
from model import Data, actual_rows, tune, predict, p_over, STATS, COMBOS, ALL

import os
TRAIN_DAYS = int(os.environ.get("TRAIN_DAYS", 21))
def dshift(d, k): return (date.fromisoformat(d) + timedelta(days=k)).isoformat()

def grade(X, th):
    """Per-row predictions, baselines and synthetic-line picks for graded rows X."""
    pr = predict(X, th)
    out = []
    for i in range(len(X)):
        row = dict(date=X.date.iat[i], name=X.name.iat[i], team=X.team.iat[i], opp=X.opp.iat[i], pos=X.pos.iat[i],
                   min=round(float(X.y_min.iat[i]), 1), projMin=round(float(pr['min'][i]), 1))
        for s in ALL:
            parts = COMBOS.get(s, [s])
            szn = sum(X[f'szn_{p}'].iat[i] for p in parts); l5 = sum(X[f'{p}_l5'].iat[i] for p in parts)
            mu = float(pr[s][i]); y = float(X[f'y_{s}'].iat[i])
            line = math.floor(szn) + 0.5                      # stand-in line: season average, rounded to .5
            po = p_over(mu, line, **th['disp'][s])
            ps = p_over(float(szn), line, **th['disp'][s])
            row[s] = dict(y=y, proj=round(mu, 2), szn=round(float(szn), 2), l5=round(float(l5), 2), line=line, pOver=round(po, 3),
                          pick='over' if po >= 0.5 else 'under', hit=int((y > line) == (po >= 0.5)), hitSzn=int((y > line) == (ps >= 0.5)))
        out.append(row)
    return out

def summarise(rows):
    s = {}
    for st in ALL:
        e = np.array([[abs(r[st]['proj'] - r[st]['y']), abs(r[st]['szn'] - r[st]['y']), abs(r[st]['l5'] - r[st]['y'])] for r in rows])
        po = np.array([r[st]['pOver'] for r in rows]); ov = np.array([r[st]['y'] > r[st]['line'] for r in rows])
        hit = np.array([r[st]['hit'] for r in rows]); conf = (po >= 0.6) | (po <= 0.4)
        hs = np.array([r[st].get('hitSzn', np.nan) for r in rows], dtype=float)
        s[st] = dict(n=len(rows), mae=round(e[:, 0].mean(), 3), maeSzn=round(e[:, 1].mean(), 3), maeL5=round(e[:, 2].mean(), 3),
                     hitRate=round(hit.mean(), 3), hitSzn=round(float(np.nanmean(hs)), 3), nConf=int(conf.sum()), hitConf=round(hit[conf].mean(), 3) if conf.any() else None,
                     brier=round(float(np.mean((po - ov) ** 2)), 4), brierBase=round(float(np.mean((ov.mean() - ov) ** 2)), 4))
    return s

if __name__ == '__main__':
    d0, d1 = sys.argv[1], sys.argv[2]
    import model as _M
    if len(sys.argv) > 3: _M.INJ_MODE = sys.argv[3]
    if len(sys.argv) > 4: _M.INJ_TIME = sys.argv[4]
    D = Data()
    allX = actual_rows(D, dshift(d0, -TRAIN_DAYS), d1)
    days, graded = [], []
    d = d0
    while d <= d1:
        tr = allX[(allX.date >= dshift(d, -TRAIN_DAYS)) & (allX.date < d)].reset_index(drop=True)
        te = allX[allX.date == d].reset_index(drop=True)
        if len(te):
            th = tune(tr)
            g = grade(te, th); graded += g
            sm = summarise(g)
            days.append(dict(date=d, nTrain=len(tr), nTest=len(te), params=th, summary=sm))
            print(d, len(tr), len(te), ' '.join(f"{s}:{sm[s]['mae']:.2f}/{sm[s]['maeSzn']:.2f}" for s in STATS),
                  '| hit', ' '.join(f"{s}:{sm[s]['hitRate']:.2f}" for s in ALL), flush=True)
        d = dshift(d, 1)
    tot = summarise(graded)
    json.dump(dict(range=[d0, d1], trainDays=TRAIN_DAYS, days=days, total=tot, rows=graded), open('backtest.json', 'w'))
    print('TOTAL'); [print(f"{s:5s} MAE {v['mae']:.2f} (szn {v['maeSzn']:.2f}, L5 {v['maeL5']:.2f}) hit {v['hitRate']:.3f} conf {v['hitConf']} n={v['nConf']} brier {v['brier']} base {v['brierBase']}") for s, v in tot.items()]
