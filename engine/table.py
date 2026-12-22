"""Flatten cached box scores into a player-game table (one row per player per game, incl. DNPs)."""
import json, glob, re
import pandas as pd
from unidecode import unidecode
def mins(s):
    m = re.match(r'PT(\d+)M([\d.]+)S', s or ''); return int(m.group(1)) + float(m.group(2)) / 60 if m else 0.0
def build():
    rows, teams = [], []
    for fn in glob.glob('cache/box_*.json'):
        b = json.load(open(fn))
        if b.get('gameStatus') != 3: continue
        d = b['gameEt'][:10]; H, A = b['homeTeam'], b['awayTeam']
        tmin = mins(H['statistics']['minutes'])
        poss = sum(t['statistics']['fieldGoalsAttempted'] + 0.44 * t['statistics']['freeThrowsAttempted'] - t['statistics']['reboundsOffensive'] + t['statistics']['turnoversTotal'] for t in (H, A)) / 2
        for t, o, home in ((H, A, 1), (A, H, 0)):
            teams.append(dict(date=d, gameId=b['gameId'], team=t['teamTricode'], opp=o['teamTricode'], home=home, poss=poss, tmin=tmin,
                              pts=t['statistics']['points'], oppPts=o['statistics']['points']))
            for p in t['players']:
                s = p['statistics']
                rows.append(dict(date=d, gameId=b['gameId'], pid=p['personId'], name=unidecode(p['name']), team=t['teamTricode'], opp=o['teamTricode'],
                                 home=home, min=mins(s['minutes']), starter=int(p.get('starter') == '1'), startPos=p.get('position') if p.get('starter') == '1' else None,
                                 reason=p.get('notPlayingReason'), desc=(p.get('notPlayingDescription') or '').strip(),
                                 pts=s['points'], reb=s['reboundsTotal'], ast=s['assists'], fg3m=s['threePointersMade'], stl=s['steals'], blk=s['blocks'],
                                 fga=s['fieldGoalsAttempted'], fta=s['freeThrowsAttempted'], tov=s['turnovers'], poss=poss, tmin=tmin))
    P = pd.DataFrame(rows).sort_values(['date', 'gameId']).reset_index(drop=True)
    T = pd.DataFrame(teams).sort_values(['date', 'gameId']).reset_index(drop=True)
    return P, T
if __name__ == '__main__':
    P, T = build(); print(P.shape, T.shape, P.date.min(), P.date.max()); print(P[P['min'] > 0][['pts','reb','ast','fg3m','stl','blk','min']].describe().round(2))
