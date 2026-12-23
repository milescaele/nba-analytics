"""Combined picks for the picks agent: nba/combined_picks.json (overwritten daily) and nba/combined/<date>.json.

For every line in the agent's feed (https://green-beans-phi.vercel.app/nba/agent_picks.json) that this model projects:
  modelChance  = this model's chance from the learning layer (engine/meta.json), or 50% + 0.7 x (raw - 50%) without it
  marketChance = Polymarket's current price for that exact player, stat and line, when Polymarket lists it
  ourChance    = model blended with the market price (weights fitted Nov 10 - Dec 21 2026), or the model alone
  chance       = average of ourChance and the agent's chance, for the side picked
  agree        = both ourChance and the agent's chance are 70%+ on the same side
Players listed Out or Doubtful on the latest official injury report are left out.
Usage: python3 combined.py [YYYY-MM-DD]   (US Eastern game date; default = today in US Eastern time)
"""
import sys, os, json, math, subprocess
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, 'engine')
import requests
from fetch import pull_all

AGENT_URL = 'https://green-beans-phi.vercel.app/nba/agent_picks.json'
CAL = 0.7
ET = datetime.now(ZoneInfo('America/New_York'))
S = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else ET.date().isoformat()
NM = {'points': 'pts', 'rebounds': 'reb', 'assists': 'ast', 'threes_made': 'fg3m', 'threes': 'fg3m', 'steals': 'stl', 'blocks': 'blk',
      'pts_reb_ast': 'pra', 'pts_reb': 'pr', 'pts_ast': 'pa', 'reb_ast': 'ra'}
os.makedirs('cache', exist_ok=True); os.makedirs('nba/combined', exist_ok=True)

# 1. the agent's lines (stop early if it has nothing for this date)
A = requests.get(AGENT_URL, timeout=60).json()
items = A if isinstance(A, list) else (A.get('picks') or A.get('lines') or [])
if isinstance(A, dict) and A.get('date') and A['date'] != S:
    print(f"agent feed is for {A['date']}, not {S}; trying the dated endpoint")
    try:
        A = requests.get(f'https://green-beans-phi.vercel.app/api/nba-picks?date={S}', timeout=60).json()
        items = A if isinstance(A, list) else (A.get('picks') or A.get('lines') or [])
    except Exception as ex: print('dated endpoint failed:', ex); items = []
print('agent lines', len(items))

# 2. model projections for the slate
if not os.path.exists('schedule.json'):
    pdf = requests.get('https://cdn.nba.com/manage/2026/08/2026-27-NBA-Regular-Season-Schedule-By-Team.pdf',
                       headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0'}, timeout=60)
    pdf.raise_for_status(); open('cache/sched.pdf', 'wb').write(pdf.content)
    subprocess.run(['pdftotext', '-layout', 'cache/sched.pdf', 'cache/sched.txt'], check=True)
    subprocess.run([sys.executable, 'parse_schedule.py', 'cache/sched.txt', 'schedule.json'], check=True, stdout=subprocess.DEVNULL)
print('games', pull_all(), flush=True)
from model import Data, p_over
import project as PJ
import polymarket as PM
import injury as I
D = Data(); P = PJ.project(D, S)
# learning layer: coefficients refit daily in the artifact pipeline on every graded pick (copied here as engine/meta.json)
import meta as MT
META = json.load(open('engine/meta.json')) if os.path.exists('engine/meta.json') else None
CTXS = MT.context(D.P, D.T, [(S, g['home'], g['away'], 1) for g in P['games']] + [(S, g['away'], g['home'], 0) for g in P['games']]) if META else {}
proj = {I.key(p['name']): p for p in P['players']}
print('players projected', len(proj))

# 3. official injury report (latest one published before now)
inj, used = {}, None
try:
    t = ET.strftime('%I_') + ('30' if ET.minute >= 30 else '00') + ET.strftime('%p')
    rep, used = I.latest_before(S, ET.date().isoformat(), t)
    for tm in (rep or {}).values(): inj.update(tm)
    print('injury report', used, len(inj), 'players listed')
except Exception as ex: print('injury report unavailable:', ex)

# 4. Polymarket prices for the exact lines the agent rates
W = json.load(open('engine/blend.json'))
try: LAD = PM.ladders(S)
except Exception as ex: print('polymarket unavailable:', ex); LAD = {}
def book(tokens):
    out = {}
    for i in range(0, len(tokens), 40):
        try:
            for b in requests.post('https://clob.polymarket.com/books', json=[{'token_id': t} for t in tokens[i:i+40]], timeout=30).json():
                bids = [float(x['price']) for x in b.get('bids', [])]; asks = [float(x['price']) for x in b.get('asks', [])]
                out[b['asset_id']] = (max(bids) if bids else None, min(asks) if asks else None)
        except Exception as ex: print('order books unavailable:', ex)
    return out
want = {}
for a in items:
    st = NM.get(str(a.get('stat', '')).lower())
    v = LAD.get((I.key(a['player']), st))
    if v:
        for x in v['lines']:
            if abs(x['line'] - float(a['line'])) < 1e-9 and x.get('token'): want[(I.key(a['player']), st, float(a['line']))] = x['token']
BK = book(sorted(set(want.values())))
toks = sorted(set(want.values()))
with ThreadPoolExecutor(8) as ex: last = dict(zip(toks, ex.map(lambda t: PM.latest_price(t), toks)))
def market_p(tok):
    """Polymarket's chance for Over: the order-book midpoint when the book is two-sided and tight, else the last traded price."""
    bid, ask = BK.get(tok, (None, None))
    if bid is not None and ask is not None and ask - bid <= 0.10 and bid > 0.02 and ask < 0.98: return (bid + ask) / 2, bid, ask
    lp = last.get(tok)
    return (lp if lp is not None and 0.02 < lp < 0.98 else None), bid, ask
lg = lambda p: math.log(p / (1 - p))
clip = lambda p: min(max(p, .02), .98)

# 5. combine
picks, skipped = [], dict(not_projected=0, injured=0, unknown_stat=0)
for a in items:
    st = NM.get(str(a.get('stat', '')).lower()); k = I.key(a['player'])
    if st is None: skipped['unknown_stat'] += 1; continue
    p = proj.get(k)
    if p is None: skipped['not_projected'] += 1; continue
    status = inj.get(k)
    if status in ('Out', 'Doubtful'): skipped['injured'] += 1; continue
    line = float(a['line']); mu = p['stats'][st]['proj']; dp = P['disp'][st]
    raw = p_over(mu, line, **dp); sd = p['stats'][st]
    if META: pm = MT.predict(META, MT.row_features(st, raw, mu, line, sd['szn'], sd['l5'], p['projMin'], CTXS.get((S, p['team'], k), {})))
    else: pm = 0.5 + CAL * (raw - 0.5)
    tok = want.get((k, st, line)); mk, bid, ask = market_p(tok) if tok else (None, None, None)
    ours = pm if mk is None else 1 / (1 + math.exp(-(W['b0'] + W['coef'][0] * lg(clip(pm)) + W['coef'][1] * lg(clip(mk)))))
    ag = a['chance'] if str(a.get('pick', '')).lower() == 'over' else 1 - a['chance']      # agent's P(over)
    fin = (ours + ag) / 2
    over = fin >= 0.5; side = (lambda q: q if over else 1 - q)
    agree = (ours >= 0.7 and ag >= 0.7) or (ours <= 0.3 and ag <= 0.3)
    picks.append(dict(player=a['player'], team=p['team'], opponent=p['opp'], stat=a['stat'], line=line, pick='Over' if over else 'Under',
                      chance=round(side(fin), 3), agentChance=round(side(ag), 3), modelChance=round(side(pm), 3),
                      marketChance=None if mk is None else round(side(mk), 3), ourChance=round(side(ours), 3), agree=agree,
                      proj=mu, polymarket=None if tok is None else dict(bid=bid, ask=ask), injury=status))
picks.sort(key=lambda x: -x['chance'])
out = dict(date=S, generatedAt=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), source='nba-analytics (milescaele)',
           injuryReport=used, agentGeneratedAt=A.get('generatedAt') if isinstance(A, dict) else None,
           counts=dict(agentLines=len(items), combined=len(picks), withMarket=sum(x['marketChance'] is not None for x in picks),
                       agree=sum(x['agree'] for x in picks), **skipped),
           notes='chance = average of ourChance (model blended with the Polymarket price when Polymarket lists the exact line, else the model) '
                 'and agentChance, for the side picked. agree = both 70%+ on the same side. Hit rate is not profit.',
           picks=picks)
json.dump(out, open('nba/combined_picks.json', 'w'), indent=1)
json.dump(out, open(f'nba/combined/{S}.json', 'w'), separators=(',', ':'))
print(json.dumps(out['counts']))
