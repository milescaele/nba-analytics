import re, json, sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
NAMES={'Atlanta':'ATL','Boston':'BOS','Brooklyn':'BKN','Charlotte':'CHA','Chicago':'CHI','Cleveland':'CLE','Dallas':'DAL','Denver':'DEN','Detroit':'DET','Golden State':'GSW','Houston':'HOU','Indiana':'IND','LA Clippers':'LAC','LA Lakers':'LAL','Memphis':'MEM','Miami':'MIA','Milwaukee':'MIL','Minnesota':'MIN','New Orleans':'NOP','New York':'NYK','Oklahoma City':'OKC','Orlando':'ORL','Philadelphia':'PHI','Phoenix':'PHX','Portland':'POR','Sacramento':'SAC','San Antonio':'SAS','Toronto':'TOR','Utah':'UTA','Washington':'WAS'}
ET=ZoneInfo('America/New_York')
pat=re.compile(r'(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+(\d+/\d+/\d+)\s+(at\s+)?((?:[A-Z][a-z]+|LA)(?: [A-Z][a-z]+)?)\s+\d+:\d+ [AP]M\s+(\d+:\d+ [AP]M)')
team=None; games={}
for line in open(sys.argv[1]):
    s=line.strip()
    if re.fullmatch(r'[A-Z]{3}',s): team=s; continue
    if not team: continue
    for d,at,opp,et in pat.findall(line):
        o=NAMES[opp.strip()]; home,away=(o,team) if at else (team,o)
        dt=datetime.strptime(d+' '+et,'%m/%d/%y %I:%M %p').replace(tzinfo=ET)
        key=(dt.date().isoformat(),home,away)
        games[key]={'dateEt':key[0],'home':home,'away':away,'tipUtc':dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}
out=sorted(games.values(),key=lambda g:(g['tipUtc'],g['home']))
json.dump(out,open(sys.argv[2],'w'),indent=0)
from collections import Counter
c=Counter(); [c.update([g['home'],g['away']]) for g in out]
print(len(out),'games; per team min/max',min(c.values()),max(c.values()))
for g in out:
    if g['dateEt']=='2026-12-23': print(g)
