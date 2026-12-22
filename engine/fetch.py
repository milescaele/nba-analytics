import requests, json, os, sys, time
H={"Host":"cdn.nba.com","User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0","Accept":"application/json, text/plain, */*","Accept-Language":"en-US,en;q=0.5","Accept-Encoding":"gzip, deflate, br","Connection":"keep-alive","Referer":"https://www.nba.com/"}
S=requests.Session(); S.headers.update(H)
def get(kind,gid,cache=True):
    fn=f"cache/{kind}_{gid}.json"
    if cache and os.path.exists(fn): return json.load(open(fn))
    url={"box":f"https://cdn.nba.com/static/json/liveData/boxscore/boxscore_{gid}.json","pbp":f"https://cdn.nba.com/static/json/liveData/playbyplay/playbyplay_{gid}.json"}[kind]
    for i in range(3):
        try:
            r=S.get(url,timeout=30)
            if r.status_code in (403,404): return None
            r.raise_for_status(); d=r.json()['game']
            if cache and (kind=='pbp' or d.get('gameStatus')==3): json.dump(d,open(fn,'w'))
            return d
        except Exception as e: time.sleep(2)
    return None
# NBA Cup window games (Dec 4-10 knockout + rescheduled games) and the Cup final use IDs outside the main range
EXTRA_IDS = ['%010d' % (22601200 + i) for i in range(1, 61)] + ['%010d' % (62600000 + i) for i in range(1, 4)]
def pull_all(threads=6):
    from concurrent.futures import ThreadPoolExecutor
    def job(gid):
        b = get('box', gid)
        if b and b.get('gameStatus') == 3: get('pbp', gid); return True
        return b is not None
    found, n = 0, 1
    with ThreadPoolExecutor(threads) as ex:
        while n < 1400:
            res = list(ex.map(job, ['%010d' % (22600000 + i) for i in range(n, n + 60)]))
            found += sum(res)
            if not any(res): break
            n += 60
        found += sum(ex.map(job, EXTRA_IDS))
    return found
