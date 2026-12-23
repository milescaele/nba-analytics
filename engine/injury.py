"""Official NBA injury report (ak-static.cms.nba.com): download, parse, and map players to availability."""
import os, re, subprocess, requests
from unidecode import unidecode

TEAMS = {'Atlanta Hawks': 'ATL', 'Boston Celtics': 'BOS', 'Brooklyn Nets': 'BKN', 'Charlotte Hornets': 'CHA', 'Chicago Bulls': 'CHI',
         'Cleveland Cavaliers': 'CLE', 'Dallas Mavericks': 'DAL', 'Denver Nuggets': 'DEN', 'Detroit Pistons': 'DET', 'Golden State Warriors': 'GSW',
         'Houston Rockets': 'HOU', 'Indiana Pacers': 'IND', 'LA Clippers': 'LAC', 'Los Angeles Clippers': 'LAC', 'Los Angeles Lakers': 'LAL',
         'Memphis Grizzlies': 'MEM', 'Miami Heat': 'MIA', 'Milwaukee Bucks': 'MIL', 'Minnesota Timberwolves': 'MIN', 'New Orleans Pelicans': 'NOP',
         'New York Knicks': 'NYK', 'Oklahoma City Thunder': 'OKC', 'Orlando Magic': 'ORL', 'Philadelphia 76ers': 'PHI', 'Phoenix Suns': 'PHX',
         'Portland Trail Blazers': 'POR', 'Sacramento Kings': 'SAC', 'San Antonio Spurs': 'SAS', 'Toronto Raptors': 'TOR', 'Utah Jazz': 'UTA',
         'Washington Wizards': 'WAS'}
STATUS = r'(Out|Doubtful|Questionable|Probable|Available)'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0'}

def key(name):
    return re.sub(r'[^a-z ]', '', unidecode(name).lower()).replace(' jr', '').replace(' iii', '').replace(' ii', '').strip()

def fetch(day, t, folder='cache/inj'):
    """day = report date (US Eastern), t like '05_00PM'. Returns local PDF path or None."""
    os.makedirs(folder, exist_ok=True)
    fn = f'{folder}/{day}_{t}.pdf'
    if not os.path.exists(fn):
        r = requests.get(f'https://ak-static.cms.nba.com/referee/injury/Injury-Report_{day}_{t}.pdf', headers=UA, timeout=40)
        if r.status_code != 200 or not r.content.startswith(b'%PDF'): return None
        open(fn, 'wb').write(r.content)
    return fn

def parse(pdf):
    txt = subprocess.run(['pdftotext', '-layout', pdf, '-'], capture_output=True, text=True).stdout
    out, date, team = [], None, None
    for line in txt.splitlines():
        m = re.search(r'(\d{2})/(\d{2})/(\d{4})\s+\d{2}:\d{2}', line)
        if m: date = f'{m.group(3)}-{m.group(1)}-{m.group(2)}'
        for full, tri in TEAMS.items():
            if full in line: team = tri; break
        m = re.search(r"([A-Z][A-Za-z'.\-]*(?: [A-Za-z'.\-]+)*, [A-Z][A-Za-z'.\-]*(?: [A-Za-z'.\-]+)*)\s{2,}" + STATUS + r'\b', line)
        if m and date and team:
            last, first = [x.strip() for x in m.group(1).split(',', 1)]
            out.append(dict(date=date, team=team, name=f'{first} {last}', key=key(f'{first} {last}'), status=m.group(2)))
    return out

def report_for(game_date, report_day, t):
    """{team: {player_key: status}} for games on game_date, from the report published report_day at t."""
    pdf = fetch(report_day, t)
    if not pdf: return None
    rep = {}
    for r in parse(pdf):
        if r['date'] == game_date: rep.setdefault(r['team'], {})[r['key']] = r['status']
    return rep

def latest_before(game_date, report_day, latest_t, step_back=6):
    """Most recent report on report_day at or before latest_t (tries the half-hours before it)."""
    from datetime import datetime, timedelta
    t0 = datetime.strptime(latest_t, '%I_%M%p')
    for k in range(step_back * 2 + 1):
        t = (t0 - timedelta(minutes=30 * k)).strftime('%I_%M%p')
        rep = report_for(game_date, report_day, t)
        if rep is not None: return rep, t
    return None, None
