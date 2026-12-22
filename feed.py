"""Player prop projections feed for the picks agent: nba/proj/<date>.json and nba/proj/latest.json.
Same engine as the "NBA prop projections" artifact (engine/), retuned daily on the last 21 days of games.
Usage: python3 feed.py [YYYY-MM-DD]   (US Eastern slate date; default = tonight's slate)
"""
import sys, os, json, math, subprocess
from datetime import datetime, timezone, timedelta
sys.path.insert(0, 'engine')
import requests
from fetch import pull_all

slate = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else (datetime.now(timezone.utc) + timedelta(hours=1)).date().isoformat()
os.makedirs('cache', exist_ok=True); os.makedirs('nba/proj', exist_ok=True)
if not os.path.exists('schedule.json'):
    pdf = requests.get('https://cdn.nba.com/manage/2026/08/2026-27-NBA-Regular-Season-Schedule-By-Team.pdf',
                       headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0'}, timeout=60)
    pdf.raise_for_status(); open('cache/sched.pdf', 'wb').write(pdf.content)
    subprocess.run(['pdftotext', '-layout', 'cache/sched.pdf', 'cache/sched.txt'], check=True)
    subprocess.run([sys.executable, 'parse_schedule.py', 'cache/sched.txt', 'schedule.json'], check=True, stdout=subprocess.DEVNULL)
print('games', pull_all(), flush=True)

from model import Data, p_over, ALL
import project as PJ
NAMES = {'pts': 'points', 'reb': 'rebounds', 'ast': 'assists', 'fg3m': 'threes_made', 'stl': 'steals', 'blk': 'blocks',
         'pra': 'pts_reb_ast', 'pr': 'pts_reb', 'pa': 'pts_ast', 'ra': 'reb_ast'}
CAL = 0.7   # stated chance = 50% + 0.7 x (model chance - 50%): calibrated on Nov 10-30, checked on Dec 1-21
MIN_SZN = {'pts': 5, 'reb': 2, 'ast': 1.5, 'fg3m': 0.8, 'stl': 0.6, 'blk': 0.6, 'pra': 8, 'pr': 7, 'pa': 6, 'ra': 3}
# how often picks at each (calibrated) chance hit in the Dec 8-21 backtest (props a book would list)
TESTED = [dict(chance='50-55%', hit=0.511), dict(chance='55-60%', hit=0.576), dict(chance='60-65%', hit=0.636),
          dict(chance='65-70%', hit=0.685), dict(chance='70%+', hit=0.745)]

D = Data()
P = PJ.project(D, slate)
players, picks = [], []
for p in P['players']:
    stats = {}
    for s in ALL:
        st = p['stats'][s]; dp = P['disp'][s]; mu = st['proj']
        lo = max(0.5, math.floor(st['lo']) - 1.5); hi = st['hi'] + 1.5
        ladder, l = {}, lo
        while l <= hi:
            ladder[f'{l:.1f}'] = round(0.5 + CAL * (p_over(mu, l, **dp) - 0.5), 3); l += 1
        fair = min(ladder, key=lambda k: abs(ladder[k] - 0.5)) if ladder else None
        stats[NAMES[s]] = dict(proj=st['proj'], median=st['med'], p25=st['lo'], p75=st['hi'], seasonAvg=st['szn'], last5Avg=st['l5'],
                               fairLine=float(fair) if fair else None, pOver=ladder)
        if st['szn'] >= MIN_SZN[s]:
            line = math.floor(st['szn']) + 0.5; po = 0.5 + CAL * (p_over(mu, line, **dp) - 0.5)
            picks.append(dict(player=p['name'], team=p['team'], opponent=p['opp'], stat=NAMES[s], line=line, lineSource='season average (stand-in)',
                              pick='Over' if po >= 0.5 else 'Under', chance=round(max(po, 1 - po), 3), proj=st['proj']))
    players.append(dict(name=p['name'], team=p['team'], opponent=p['opp'], home=bool(p['home']), pos=p['pos'], projMin=p['projMin'],
                        minSeason=p['minSzn'], minLast5=p['minL5'], gamesPlayed=p['gp'], note=p['note'], stats=stats))
picks.sort(key=lambda x: -x['chance'])
best, seen = [], set()
for x in picks:
    if x['chance'] < 0.6 or x['player'] in seen: continue
    seen.add(x['player']); best.append(x)
    if len(best) >= 30: break
out = dict(date=slate, generatedAt=P['generatedAt'], trainedOn=P['trainedOn'],
           games=[dict(home=g['home'], away=g['away'], tipUtc=g['tipUtc']) for g in P['games']],
           players=players, assumedOut=P['out'], bestPicks=best,
           meta=dict(model='minutes x per-minute rate x opponent-by-position x pace; retuned daily on the last 21 days',
                     pOver='stats.<stat>.pOver maps a .5 line to the chance of going over it; for another line, use the nearest or the fair line',
                     testedHitRate=TESTED,
                     notes=['date is the US Eastern game date (same as nba/latest.json)',
                            'bestPicks use a stand-in line at the season average; compare with your real line before using',
                            "assumedOut = missed the team's last game injured; not the official injury report",
                            'same numbers as the NBA prop projections artifact']))
for fn in (f'nba/proj/{slate}.json', 'nba/proj/latest.json'):
    json.dump(out, open(fn, 'w'), indent=1)
print('feed', slate, len(players), 'players', len(best), 'best picks')
