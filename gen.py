"""Daily NBA analytics JSON for the picks agent.
Usage: python3 gen.py YYYY-MM-DD(ET slate date) out_dir
Data: cdn.nba.com liveData box scores + play-by-play (cached in cache/), schedule.json from the official NBA schedule PDF.
"""
import json, glob, re, sys, math, os
from collections import defaultdict, Counter
from datetime import datetime, timezone, date, timedelta
from unidecode import unidecode

SLATE = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else 'out'
POS = ['PG', 'SG', 'SF', 'PF', 'C']

def mins(s):
    m = re.match(r'PT(\d+)M([\d.]+)S', s or '')
    return int(m.group(1)) + float(m.group(2)) / 60 if m else 0.0

def r(x, n=1):
    return None if x is None else round(x, n)

# ---------- load completed games before the slate ----------
games = []
for fn in glob.glob('cache/box_*.json'):
    b = json.load(open(fn))
    if b.get('gameStatus') != 3: continue
    d = b['gameEt'][:10]
    if d >= SLATE: continue
    pbp = f"cache/pbp_{b['gameId']}.json"
    b['_pbp'] = json.load(open(pbp))['actions'] if os.path.exists(pbp) else []
    b['_date'] = d
    games.append(b)
games.sort(key=lambda g: (g['_date'], g['gameId']))

# ---------- per team-game rows ----------
TG = defaultdict(list)        # team -> list of team-game dicts
PG = defaultdict(list)        # personId -> list of player-game dicts
INFO = {}                     # personId -> name/team (latest)
for g in games:
    sides = {'home': g['homeTeam'], 'away': g['awayTeam']}
    poss = {}
    for k, t in sides.items():
        s = t['statistics']
        poss[k] = s['fieldGoalsAttempted'] + 0.44 * s['freeThrowsAttempted'] - s['reboundsOffensive'] + s['turnoversTotal']
    gp = (poss['home'] + poss['away']) / 2
    tmin = mins(g['homeTeam']['statistics']['minutes'])
    # shot zones from play-by-play, by shooting team
    zones = defaultdict(lambda: Counter())
    for a in g['_pbp']:
        if a.get('isFieldGoal') != 1: continue
        tc = a.get('teamTricode'); made = a.get('shotResult') == 'Made'
        dist = a.get('shotDistance') or 0
        if a['actionType'] == '2pt' and dist <= 4:
            zones[tc]['rimA'] += 1; zones[tc]['rimM'] += made
        if a['actionType'] == '3pt':
            x = a.get('x'); base_ft = min(x, 100 - x) * 0.94 if x is not None else 99
            if base_ft < 14:  # within 14 ft of the baseline = corner 3
                zones[tc]['c3A'] += 1; zones[tc]['c3M'] += made
            else:
                zones[tc]['ab3A'] += 1; zones[tc]['ab3M'] += made
    for k, t in sides.items():
        o = sides['away' if k == 'home' else 'home']
        s, os_ = t['statistics'], o['statistics']
        row = dict(gameId=g['gameId'], date=g['_date'], team=t['teamTricode'], opp=o['teamTricode'], home=k == 'home',
                   poss=gp, min=tmin, pts=s['points'], oppPts=os_['points'],
                   pace=48 * gp / (tmin / 5),
                   fga=s['fieldGoalsAttempted'], fta=s['freeThrowsAttempted'], tov=s['turnoversTotal'],
                   oreb=s['reboundsOffensive'], dreb=s['reboundsDefensive'],
                   fbPts=s['pointsFastBreak'], oppFbPts=os_['pointsFastBreak'],
                   oppPaint=os_['pointsInThePaint'], oppFga=os_['fieldGoalsAttempted'], oppFta=os_['freeThrowsAttempted'],
                   opp3a=os_['threePointersAttempted'], opp3m=os_['threePointersMade'],
                   oppOreb=os_['reboundsOffensive'], oppTov=os_['turnoversTotal'],
                   z=zones[t['teamTricode']], oz=zones[o['teamTricode']],
                   margin=s['points'] - os_['points'], starters=[], inactive={})
        TG[t['teamTricode']].append(row)
        for p in t['players']:
            pid = p['personId']; st = p['statistics']; m = mins(st['minutes'])
            INFO[pid] = dict(name=unidecode(p['name']), team=t['teamTricode'])
            if p.get('starter') == '1' and p.get('position'): row['starters'].append(pid)
            if p.get('status') == 'INACTIVE' or p.get('played') == '0':
                row['inactive'][pid] = (p.get('notPlayingReason') or 'DNP', (p.get('notPlayingDescription') or '').strip())
            PG[pid].append(dict(gameId=g['gameId'], date=g['_date'], team=t['teamTricode'], opp=o['teamTricode'], min=m,
                                played=m > 0, starter=p.get('starter') == '1', startPos=p.get('position') if p.get('starter') == '1' else None,
                                reason=p.get('notPlayingReason'), desc=(p.get('notPlayingDescription') or '').strip(),
                                pts=st['points'], reb=st['reboundsTotal'], ast=st['assists'], fg3m=st['threePointersMade'],
                                stl=st['steals'], blk=st['blocks'], fga=st['fieldGoalsAttempted'], fg3a=st['threePointersAttempted'],
                                fta=st['freeThrowsAttempted'], tov=st['turnovers'],
                                tFga=s['fieldGoalsAttempted'], tFta=s['freeThrowsAttempted'], tTov=s['turnoversTotal'], tMin=tmin))

# ---------- positions: most common start position, else nearest starter profile ----------
def per36(rows, k):
    m = sum(x['min'] for x in rows if x['played'])
    return 36 * sum(x[k] for x in rows if x['played']) / m if m else 0
feat = lambda rows: [per36(rows, 'ast'), per36(rows, 'reb'), per36(rows, 'fg3a'), per36(rows, 'blk') * 3]
POSOF = {}
cent = defaultdict(list)
for pid, rows in PG.items():
    c = Counter(x['startPos'] for x in rows if x['startPos'] in POS)
    if c:
        POSOF[pid] = c.most_common(1)[0][0]
        if sum(x['min'] for x in rows) > 150: cent[POSOF[pid]].append(feat(rows))
cent = {p: [sum(v[i] for v in vs) / len(vs) for i in range(4)] for p, vs in cent.items()}
for pid, rows in PG.items():
    if pid in POSOF: continue
    f = feat(rows)
    POSOF[pid] = min(cent, key=lambda p: sum((f[i] - cent[p][i]) ** 2 for i in range(4)))

# ---------- team season numbers ----------
def tsum(rows, k): return sum(x[k] for x in rows)
T = {}
for tm, rows in TG.items():
    n = len(rows); poss = tsum(rows, 'poss')
    z = Counter(); oz = Counter()
    for x in rows: z.update(x['z']); oz.update(x['oz'])
    T[tm] = dict(n=n, pace=sum(x['pace'] for x in rows) / n, poss=poss / n,
                 ortg=100 * tsum(rows, 'pts') / poss, drtg=100 * tsum(rows, 'oppPts') / poss,
                 fbPts=tsum(rows, 'fbPts') / n,
                 d=dict(  # defence: what opponents do against this team (higher = worse for defence unless noted)
                     rimPct=oz['rimM'] / max(oz['rimA'], 1), rimRate=100 * oz['rimA'] / poss,
                     c3Rate=100 * oz['c3A'] / poss, c3Pct=oz['c3M'] / max(oz['c3A'], 1),
                     ab3Pct=oz['ab3M'] / max(oz['ab3A'], 1), threeRate=tsum(rows, 'opp3a') / max(tsum(rows, 'oppFga'), 1),
                     fbAllowed=tsum(rows, 'oppFbPts') / n, paintAllowed=tsum(rows, 'oppPaint') / n,
                     ftRate=tsum(rows, 'oppFta') / max(tsum(rows, 'oppFga'), 1),
                     orebPct=tsum(rows, 'oppOreb') / max(tsum(rows, 'oppOreb') + tsum(rows, 'dreb'), 1),
                     tovForced=100 * tsum(rows, 'oppTov') / poss))
LG_PACE = sum(t['pace'] for t in T.values()) / len(T)
LG_POSS = sum(t['poss'] for t in T.values()) / len(T)
LABELS = {'rimPct': ('rim protection', 'opp FG% at rim', '%'), 'rimRate': ('paint protection', 'opp rim attempts/100', ''),
          'c3Rate': ('corner 3 defence', 'opp corner 3PA/100', ''), 'c3Pct': ('corner 3 contests', 'opp corner 3P%', '%'),
          'ab3Pct': ('above-break 3 defence', 'opp above-break 3P%', '%'), 'fbAllowed': ('transition defence', 'opp fast-break pts/g', ''),
          'paintAllowed': ('paint defence', 'opp paint pts/g', ''), 'ftRate': ('fouling', 'opp FTA/FGA', ''),
          'orebPct': ('defensive rebounding', 'opp OREB%', '%'), 'tovForced': ('forcing turnovers', 'opp TOV/100', '')}
def rank(metric, higher_bad=True):
    order = sorted(T, key=lambda t: T[t]['d'][metric], reverse=higher_bad)  # rank 1 = worst
    return {t: i + 1 for i, t in enumerate(order)}
RANKS = {m: rank(m, m != 'tovForced') for m in LABELS}
def weaknesses(tm):
    out = []
    for m, (lab, desc, unit) in LABELS.items():
        rk = RANKS[m][tm]
        if rk <= 5:
            v = T[tm]['d'][m]; vs = f"{100*v:.1f}%" if unit == '%' else (f"{v:.2f}" if m == 'ftRate' else f"{v:.1f}")
            out.append((rk, f"{lab} ({desc} {vs}, {ordinal(31-rk)} of 30)"))
    return [s for _, s in sorted(out)]
def ordinal(n): return f"{n}{'th' if 11 <= n % 100 <= 13 else {1:'st',2:'nd',3:'rd'}.get(n % 10, 'th')}"

# allows by position: per game totals by opposing players at each position
ALLOW = {}
for tm, rows in TG.items():
    acc = {p: Counter() for p in POS}
    gids = {x['gameId'] for x in rows}
    for pid, prow in PG.items():
        for x in prow:
            if x['gameId'] in gids and x['team'] != tm and x['played']:
                c = acc[POSOF[pid]]
                for k in ('pts', 'reb', 'ast', 'fg3m', 'stl', 'blk'): c[k] += x[k]
    ALLOW[tm] = {p: {k: r(acc[p][k] / len(rows)) for k in ('pts', 'reb', 'ast', 'fg3m', 'stl', 'blk')} for p in POS}
LG_ALLOW = {p: {k: sum(ALLOW[t][p][k] for t in T) / len(T) for k in ('pts', 'reb', 'ast', 'fg3m')} for p in POS}

# ---------- schedule ----------
SCHED = json.load(open('schedule.json'))
slate = [g for g in SCHED if g['dateEt'] == SLATE]
played_dates = defaultdict(set)
for g in SCHED: played_dates[g['home']].add(g['dateEt']); played_dates[g['away']].add(g['dateEt'])
for tm, rows in TG.items():
    for x in rows: played_dates[tm].add(x['date'])
prev = (date.fromisoformat(SLATE) - timedelta(days=1)).isoformat()
def rest_days(tm):
    ds = sorted(d for d in played_dates[tm] if d < SLATE)
    return (date.fromisoformat(SLATE) - date.fromisoformat(ds[-1])).days - 1 if ds else None

# ---------- players ----------
def usage(rows):
    num = sum((x['fga'] + 0.44 * x['fta'] + x['tov']) * x['tMin'] / 5 for x in rows)
    den = sum(x['min'] * (x['tFga'] + 0.44 * x['tFta'] + x['tTov']) for x in rows)
    return num / den if den else None
def avg(rows, k): return sum(x[k] for x in rows) / len(rows) if rows else None

slate_teams = {g['home'] for g in slate} | {g['away'] for g in slate}
players = []
team_out = defaultdict(list)
for tm in slate_teams:
    last = TG[tm][-1]
    roster = [pid for pid, i in INFO.items() if i['team'] == tm and PG[pid][-1]['gameId'] == last['gameId']]
    for pid in roster:
        rsn, desc = last['inactive'].get(pid, (None, ''))
        if rsn and 'INJURY' in rsn:
            ap = [x for x in PG[pid] if x['played']]
            if ap and avg(ap, 'min') >= 18: team_out[tm].append((pid, desc))
for tm in sorted(slate_teams):
    last = TG[tm][-1]; outs = dict(team_out[tm])
    for pid, i in INFO.items():
        if i['team'] != tm or PG[pid][-1]['gameId'] != last['gameId']: continue
        rows = [x for x in PG[pid] if x['team'] == tm]
        app = [x for x in rows if x['played']]
        if not app: continue
        l5 = app[-5:]; l10_team = rows[-10:]
        mSzn, mL5 = avg(app, 'min'), avg(l5, 'min')
        if mSzn < 8 and sum(x['played'] for x in l10_team) < 3: continue   # deep bench, skip
        rsn, desc = last['inactive'].get(pid, (None, ''))
        status, note = 'available', []
        if rsn and 'INJURY' in rsn:
            status = 'out'; note.append(f"missed last game ({desc or 'injury'}); assumed out, not confirmed")
        elif rsn and 'REST' in rsn:
            note.append('rested last game')
        elif rsn:
            note.append({'DNP': "DNP last game (coach's decision)", 'INACTIVE_COACH': "inactive last game (coach's decision)",
                         'INACTIVE_GLEAGUE_TWOWAY': 'inactive last game (G League / two-way)', 'INACTIVE_PERSONAL': 'inactive last game (personal)'}
                        .get(rsn, f"did not play last game ({rsn.replace('_',' ').lower()})"))
        proj = 0.6 * mL5 + 0.4 * mSzn
        # with/without the team's current key absences
        others = [o for o in outs if o != pid]
        if status == 'available' and others:
            team_g = {x['gameId']: x for x in TG[tm]}
            def absent(gid, o): return not any(y['gameId'] == gid and y['played'] for y in PG[o])
            wo = [x for x in app if all(absent(x['gameId'], o) for o in others)]
            if len(wo) >= 2:
                mWo = avg(wo, 'min'); proj = 0.5 * proj + 0.5 * mWo
                uWo, uAll = usage(wo), usage(app)
                names = ', '.join(INFO[o]['name'].split()[-1] for o in others)
                if mWo - mSzn >= 2 or (uWo and uAll and uWo - uAll >= 0.02):
                    note.append(f"min {mWo:.1f} / usage {100*uWo:.0f}% in {len(wo)} games without {names} (season {mSzn:.1f} / {100*uAll:.0f}%)")
        if status == 'out': proj = 0.0
        if status == 'available' and rsn is None and l5 and abs(mL5 - mSzn) >= 4:
            note.append(f"minutes {'up' if mL5 > mSzn else 'down'} recently ({mL5:.1f} L5 v {mSzn:.1f} season)")
        st = lambda rr: {k: r(avg(rr, k)) for k in ('pts', 'reb', 'ast', 'fg3m', 'stl', 'blk')}
        players.append(dict(name=i['name'], team=tm, pos=POSOF[pid], projMin=r(proj), minL5=r(mL5), minSzn=r(mSzn),
                            usageL5=r(usage(l5), 3), usageSzn=r(usage(app), 3),
                            fgaL5=r(avg(l5, 'fga')), fg3aL5=r(avg(l5, 'fg3a')), ftaL5=r(avg(l5, 'fta')),
                            fgaSzn=r(avg(app, 'fga')), fg3aSzn=r(avg(app, 'fg3a')),
                            statsL5=st(l5), statsSzn=st(app), gp=len(app),
                            projStarter=pid in last['starters'] and status == 'available',
                            status=status, roleNote='; '.join(note)))
players.sort(key=lambda p: (p['team'], -p['projMin']))

# ---------- games ----------
# blowout model: margin ~ Normal(expected, sd); sd fitted to this season's results
res = []
for tm, rows in TG.items():
    for x in rows:
        if x['home']:
            exp = (T[x['team']]['ortg'] - T[x['team']]['drtg'] - (T[x['opp']]['ortg'] - T[x['opp']]['drtg'])) / 2 * x['poss'] / 100
            res.append((exp, x['margin']))
HCA = sum(m - e for e, m in res) / len(res)
SD = math.sqrt(sum((m - e - HCA) ** 2 for e, m in res) / len(res))
BIG = 15
def p_blowout(mu): # P(|margin| >= BIG)
    cdf = lambda z: 0.5 * (1 + math.erf(z / math.sqrt(2)))
    return 1 - cdf((BIG - mu) / SD) + cdf((-BIG - mu) / SD)
emp = sum(abs(m) >= BIG for _, m in res) / len(res); mod = sum(p_blowout(e + HCA) for e, _ in res) / len(res)

gout = []
for g in slate:
    h, a = g['home'], g['away']
    pace = T[h]['pace'] * T[a]['pace'] / LG_PACE
    poss = T[h]['poss'] * T[a]['poss'] / LG_POSS
    netd = (T[h]['ortg'] - T[h]['drtg'] - (T[a]['ortg'] - T[a]['drtg'])) / 2
    mu = netd * poss / 100 + HCA
    notes = []
    for off, de in ((h, a), (a, h)):
        if RANKS['fbAllowed'][de] <= 8 and T[off]['fbPts'] >= sorted(t['fbPts'] for t in T.values())[-10]:
            notes.append(f"{off} run (fast-break {T[off]['fbPts']:.1f}/g) v {de} weak transition D")
        if RANKS['rimPct'][de] <= 6: notes.append(f"{de} weak rim protection (opp {100*T[de]['d']['rimPct']:.1f}% at rim)")
        if RANKS['c3Rate'][de] <= 6: notes.append(f"{de} concede corner 3s ({T[de]['d']['c3Rate']:.1f} corner 3PA/100)")
        if RANKS['orebPct'][de] <= 6: notes.append(f"{de} weak on defensive glass (opp OREB {100*T[de]['d']['orebPct']:.1f}%)")
    for t in (h, a):
        rd = rest_days(t)
        if rd == 0: notes.append(f"{t} on 2nd night of back-to-back")
    if pace >= LG_PACE + 2: notes.append('fast-paced matchup')
    if pace <= LG_PACE - 2: notes.append('slow-paced matchup')
    for t in (h, a):
        for pid, desc in team_out[t]: notes.append(f"{t} without {INFO[pid]['name']} last game ({desc or 'injury'})")
    gout.append(dict(home=h, away=a, tipUtc=g['tipUtc'], projPace=r(pace), projPossessions=r(poss),
                     projMarginHome=r(mu), blowoutRisk=r(p_blowout(mu), 2), notes=notes))

teams = {}
for tm in sorted(slate_teams):
    rd = rest_days(tm)
    teams[tm] = dict(pace=r(T[tm]['pace']), ortg=r(T[tm]['ortg']), drtg=r(T[tm]['drtg']), b2b=rd == 0, restDays=rd,
                     gp=T[tm]['n'], allowsByPos=ALLOW[tm], weaknesses=weaknesses(tm))

out = dict(date=SLATE, generatedAt=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
           games=gout, teams=teams, players=players,
           meta=dict(source='cdn.nba.com box scores and play-by-play; official NBA schedule PDF',
                     gamesThrough=games[-1]['_date'] if games else None, gamesUsed=len(games),
                     leaguePace=r(LG_PACE), leagueAllowsByPos={p: {k: r(v) for k, v in d.items()} for p, d in LG_ALLOW.items()},
                     blowoutDef=f"|final margin| >= {BIG}", blowoutModel=dict(homeCourt=r(HCA, 2), marginSd=r(SD, 2), seasonRate=r(emp, 3), modelMeanRate=r(mod, 3)),
                     notes=["date is the US Eastern game date (= SGT date when generated at 13:30 SGT)",
                            "status 'out' = inactive with injury in team's most recent game; not the official injury report",
                            "positions: most frequent starting position; non-starters assigned by statistical profile",
                            "allowsByPos = per-game totals by opposing players at that position",
                            "usage = possession-ending share while on court (FGA + 0.44*FTA + TOV)",
                            "projMin = 0.6*L5 + 0.4*season (appearances), blended 50/50 with minutes in games without current key absentees when >= 2 such games"]))
os.makedirs(OUT, exist_ok=True)
for fn in (f'{OUT}/{SLATE}.json', f'{OUT}/latest.json'):
    json.dump(out, open(fn, 'w'), indent=1, ensure_ascii=True)
print('ok', len(gout), 'games', len(teams), 'teams', len(players), 'players; through', out['meta']['gamesThrough'])
print('blowout', out['meta']['blowoutModel'])
