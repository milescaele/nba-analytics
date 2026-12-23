"""Polymarket NBA player-prop lines (free Gamma API, no key). Used for Best picks and for grading against real lines."""
import json, re, time, requests
from injury import key

API = 'https://gamma-api.polymarket.com'
SERIES = 10345                     # Polymarket's NBA series
SM = {'points': 'pts', 'rebounds': 'reb', 'assists': 'ast', 'threes': 'fg3m', 'steals': 'stl', 'blocks': 'blk'}

def events_for(date):
    """Polymarket NBA game events whose slug ends with the US Eastern game date, open or closed."""
    out = []
    for closed in ('false', 'true'):
        off = 0
        while off < 1000:
            r = requests.get(f'{API}/events', params={'series_id': SERIES, 'closed': closed, 'limit': 100, 'offset': off,
                                                     'order': 'startDate', 'ascending': 'false'}, timeout=60)
            r.raise_for_status(); d = r.json()
            out += [e for e in d if e.get('slug', '').endswith(date)]
            ds = [re.search(r'(\d{4}-\d{2}-\d{2})$', e.get('slug', '')) for e in d]
            ds = [m.group(1) for m in ds if m]
            if not d or (ds and min(ds) < date): break
            off += 100; time.sleep(0.2)
    seen, uniq = set(), []
    for e in out:
        if e['id'] not in seen: seen.add(e['id']); uniq.append(e)
    return uniq

def ladders(date):
    """{(player_key, stat): {'name', 'lines': [{line, mid, bid, ask, two_sided}]}} for one slate."""
    L = {}
    for e in events_for(date):
        for m in e.get('markets', []):
            s = SM.get(m.get('sportsMarketType'))
            if not s or m.get('line') is None: continue
            name = m['question'].split(':')[0].strip()
            try: mid = float(json.loads(m['outcomePrices'])[0])
            except Exception: mid = None
            bid, ask = m.get('bestBid'), m.get('bestAsk')
            two = bid is not None and ask is not None and bid > 0.02 and ask < 0.98 and ask - bid <= 0.10
            try: tok = json.loads(m['clobTokenIds'])[0]
            except Exception: tok = None
            L.setdefault((key(name), s), {'name': name, 'lines': []})['lines'].append(
                dict(line=float(m['line']), mid=mid, bid=bid, ask=ask, two_sided=two, token=tok, tip=m.get('gameStartTime')))
    for v in L.values(): v['lines'].sort(key=lambda x: x['line'])
    return L

def main_line(lines, season_avg):
    """The ladder line a book would treat as the main line: nearest the player's season average (validated Nov-Dec 2026:
    47.8% of these went over). Ties go to the lower line."""
    if not lines: return None
    return min(lines, key=lambda x: (abs(x['line'] - season_avg), x['line']))

def latest_price(token, before_ts=None):
    """Latest traded/quoted price of the 'over' (Yes) side from Polymarket's price history (data-api, free)."""
    import datetime as dt
    now = int(dt.datetime.now(dt.timezone.utc).timestamp()) if before_ts is None else int(before_ts)
    r = requests.get('https://data-api.polymarket.com/v2/prices-history',
                     params={'tokenId': token, 'start': now - 48 * 3600, 'end': now, 'bucketSeconds': 3600}, timeout=40)
    if r.status_code != 200: return None
    d = [p for p in r.json().get('data', []) if p['timestamp'] <= now]
    return d[-1]['price'] if d else None
