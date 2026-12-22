"""Daily entry point: pull finished games from cdn.nba.com, then build nba/<slate>.json and nba/latest.json.
Slate = US Eastern game date. Runs at ~12:50 SGT (slate = that SGT date) and ~06:00 SGT (refresh of the same slate).
Override: python3 run.py 2026-12-23
"""
import sys, os, subprocess
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from fetch import get

slate = sys.argv[1] if len(sys.argv) > 1 else (datetime.now(timezone.utc) + timedelta(hours=1)).date().isoformat()
os.makedirs('cache', exist_ok=True)

# schedule: official NBA 2026-27 schedule PDF -> schedule.json (needs pdftotext from poppler-utils)
if not os.path.exists('schedule.json'):
    import requests
    pdf = requests.get('https://cdn.nba.com/manage/2026/08/2026-27-NBA-Regular-Season-Schedule-By-Team.pdf',
                       headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0'}, timeout=60)
    pdf.raise_for_status()
    open('cache/sched.pdf', 'wb').write(pdf.content)
    subprocess.run(['pdftotext', '-layout', 'cache/sched.pdf', 'cache/sched.txt'], check=True)
    subprocess.run([sys.executable, 'parse_schedule.py', 'cache/sched.txt', 'schedule.json'], check=True)

def job(n):
    gid = '%010d' % (22600000 + n)
    b = get('box', gid)
    if b and b.get('gameStatus') == 3:
        get('pbp', gid)
        return True
    return b is not None

# walk game ids in chunks; stop after a chunk with no games at all (the season's unplayed ids)
n, CH, found = 1, 60, 0
with ThreadPoolExecutor(6) as ex:
    while n < 1400:
        res = list(ex.map(job, range(n, n + CH)))
        found += sum(res)
        if not any(res): break
        n += CH
print('games found', found, '| slate', slate)
subprocess.run([sys.executable, 'gen.py', slate, 'nba'], check=True)
