"""Step 3: save the sportsbooks' closing prop lines and the pregame injury report for every game.
Usage: python scripts/archive.py site/data.json archive

How it works:
- Every run, the prop prices and injury report for games that haven't started go into a "live" snapshot
  (site/archive_live.json, published with the site so the next run can pick it up; LIVE_URL in GitHub Actions).
- Once a game has started, its last snapshot is final: it moves into ARCHIVE/props/YYYYMMDD.json and
  ARCHIVE/injuries/YYYYMMDD.json, which the workflow commits to the `archive` branch.
So the archive only changes a few times a day (when games tip off), and each game is written once.
"""
import json, os, sys, urllib.request, datetime

DATA = sys.argv[1] if len(sys.argv) > 1 else 'site/data.json'
ARC = sys.argv[2] if len(sys.argv) > 2 else 'archive'
LIVE = os.path.join(os.path.dirname(DATA), 'archive_live.json')
D = json.load(open(DATA, encoding='utf-8'))
now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%MZ')

def load_live():
    try: return json.load(open(LIVE, encoding='utf-8'))
    except Exception: pass
    url = os.environ.get('LIVE_URL')
    if url:
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': '*/*'})
            return json.load(urllib.request.urlopen(req, timeout=20))
        except Exception as ex: print('no published live snapshot yet:', ex)
    return {'games': {}}
live = load_live()
games = {g['id']: g for g in D['games']}

# 1) snapshot games that haven't started
props_by_game = {}
for m in D.get('markets', []):
    if m.get('type') != 'prop' or not m.get('pid') or games.get(m.get('game'), {}).get('state') != 'pre': continue
    k = f"{m['pid']}|{m['stat']}|{m['line']:g}"
    e = props_by_game.setdefault(m['game'], {}).setdefault(k, {'pid': m['pid'], 'name': m.get('player'), 'stat': m['stat'], 'line': m['line']})
    e['o' if m['side'] == 'over' else 'u'] = m['prices']
for gid, g in games.items():
    if g['state'] != 'pre': continue
    teams = (g['away']['abbr'], g['home']['abbr'])
    inj = [{'team': i['team'], 'player': i['player'], 'status': i['status']} for i in D.get('injuries', []) if i['team'] in teams]
    old = live['games'].get(gid, {})
    live['games'][gid] = {'day': g['day'], 'at': now, 'teams': teams,
                          'props': props_by_game.get(gid) or old.get('props', {}),   # keep the last prices if books pulled them early
                          'injuries': inj}

# 2) games that have started: their last snapshot is the closing one
moved = 0
for gid in list(live['games']):
    g = games.get(gid)
    if g and g['state'] == 'pre': continue
    snap = live['games'].pop(gid)
    if g is None and snap['day'] >= min((x['day'] for x in games.values()), default=snap['day']): continue  # not on the board: drop
    day = snap['day']
    for kind, payload in (('props', snap['props']), ('injuries', snap['injuries'])):
        if not payload: continue
        path = os.path.join(ARC, kind, day + '.json'); os.makedirs(os.path.dirname(path), exist_ok=True)
        try: cur = json.load(open(path, encoding='utf-8'))
        except Exception: cur = {}
        cur[gid] = {'at': snap['at'], 'teams': snap['teams'], 'data': payload}
        json.dump(cur, open(path, 'w', encoding='utf-8'), separators=(',', ':'), sort_keys=True)
    moved += 1

json.dump(live, open(LIVE, 'w', encoding='utf-8'), separators=(',', ':'))
print(f"archive: {len(live['games'])} games in the live snapshot, {moved} finalized this run")
