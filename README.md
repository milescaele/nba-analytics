# NBA daily analytics

Daily JSON for an NBA picks agent: projected minutes and usage, defence allowed by position, shot-zone weaknesses, pace and blowout risk.

- `nba/latest.json`: the most recent slate
- `nba/<YYYY-MM-DD>.json`: one file per US Eastern game date

Built by GitHub Actions at about 12:50 SGT (04:50 UTC) and refreshed at about 06:00 SGT (22:00 UTC). GitHub can start scheduled jobs late, sometimes by 15 minutes or more.

Data: cdn.nba.com box scores and play-by-play, and the official 2026-27 NBA schedule PDF (`schedule.json`). Field notes are in each file's `meta.notes`.

Run locally: `pip install -r requirements.txt && python3 run.py [YYYY-MM-DD]`
