"""Step 1: the next few days of games (with live status), DraftKings lines, standings, injuries, player stats and game logs (ESPN).
Usage: python scripts/build_data.py site/data.json   (set SLATE_DATE=YYYYMMDD to start the window on another day)"""
import json, sys, os, datetime, urllib.request, concurrent.futures as cf
OUT = sys.argv[1] if len(sys.argv) > 1 else 'site/data.json'
def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': '*/*'})
    return json.load(urllib.request.urlopen(req, timeout=30))

DAYS_AHEAD = 3       # today plus the next two days of games
DAY_STARTS_HOUR = 4  # the "day" runs 4am-4am Eastern, so late West Coast games stay on today's board

def us_eastern_now():
    now = datetime.datetime.now(datetime.timezone.utc)
    y = now.year  # US DST: second Sunday of March to first Sunday of November, 2am local
    mar = datetime.datetime(y, 3, 8, 7, tzinfo=datetime.timezone.utc); mar += datetime.timedelta(days=(6 - mar.weekday()) % 7)
    nov = datetime.datetime(y, 11, 1, 6, tzinfo=datetime.timezone.utc); nov += datetime.timedelta(days=(6 - nov.weekday()) % 7)
    off = -4 if mar <= now < nov else -5
    return now + datetime.timedelta(hours=off), off

def us_eastern_today():
    et, _ = us_eastern_now()
    if et.hour < DAY_STARTS_HOUR: et -= datetime.timedelta(days=1)
    return et.strftime('%Y%m%d')

ESPN = 'https://site.api.espn.com/apis'
STATS = 'https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/statistics/byathlete?region=us&lang=en&contentorigin=espn&isqualified=false&limit=250&sort=offensive.avgPoints:desc'
day = os.environ.get('SLATE_DATE') or us_eastern_today()
d0 = datetime.datetime.strptime(day, '%Y%m%d')
days = [(d0 + datetime.timedelta(days=i)).strftime('%Y%m%d') for i in range(DAYS_AHEAD)]
RAW = {
    'today.json': {'events': [e for d in days for e in get(f'{ESPN}/site/v2/sports/basketball/nba/scoreboard?dates={d}').get('events', [])]},
    'standings.json': get(f'{ESPN}/v2/sports/basketball/nba/standings'),
    'injuries.json': get(f'{ESPN}/site/v2/sports/basketball/nba/injuries'),
    'stats.json': get(STATS + '&page=1'),
}
def load(n): return RAW[n]
print('slate days', days)
_, ET_OFF = us_eastern_now()
def et_day(iso):
    t = datetime.datetime.fromisoformat(iso.replace('Z', '+00:00')) + datetime.timedelta(hours=ET_OFF)
    return t.strftime('%Y%m%d')

# --- Games for the next few days (with live status + score so finished games show as Final)
today = load('today.json')
games, playing = [], set()
for e in today['events']:
    c = e['competitions'][0]
    t = {x['homeAway']: x for x in c['competitors']}
    def tm(x):
        rec = next((r['summary'] for r in x.get('records', []) if r.get('type') in ('total', None) or r.get('name') == 'overall'), '')
        return {'abbr': x['team']['abbreviation'], 'name': x['team']['displayName'], 'record': rec, 'score': x.get('score')}
    st_ = (e.get('status') or {}).get('type') or {}
    g = {'id': e['id'], 'date': e['date'], 'day': et_day(e['date']), 'away': tm(t['away']), 'home': tm(t['home']),
         'state': st_.get('state', 'pre'), 'status': st_.get('shortDetail') or st_.get('detail') or ''}
    o = (c.get('odds') or [{}])[0]
    if o and g['state'] == 'pre':
        ml = o.get('moneyline', {}); ps = o.get('pointSpread', {}); tot = o.get('total', {})
        g['odds'] = {
            'book': o.get('provider', {}).get('name'),
            'spread': o.get('spread'), 'details': o.get('details'), 'total': o.get('overUnder'),
            'mlHome': ml.get('home', {}).get('close', {}).get('odds'), 'mlAway': ml.get('away', {}).get('close', {}).get('odds'),
            'mlHomeOpen': ml.get('home', {}).get('open', {}).get('odds'), 'mlAwayOpen': ml.get('away', {}).get('open', {}).get('odds'),
            'spreadHomeOpen': ps.get('home', {}).get('open', {}).get('line'), 'spreadHome': ps.get('home', {}).get('close', {}).get('line'),
            'totalOpen': tot.get('over', {}).get('open', {}).get('line'),
            'spreadHomeOdds': ps.get('home', {}).get('close', {}).get('odds'), 'spreadAwayOdds': ps.get('away', {}).get('close', {}).get('odds'),
            'spreadAway': ps.get('away', {}).get('close', {}).get('line'),
            'overOdds': tot.get('over', {}).get('close', {}).get('odds'), 'underOdds': tot.get('under', {}).get('close', {}).get('odds'),
        }
    if g['day'] not in days: continue
    games.append(g); playing |= {g['away']['abbr'], g['home']['abbr']}
games.sort(key=lambda g: g['date'])

# --- Every finished game this season (up to BACKTEST_DAYS back): final score, DraftKings closing lines and starters.
# Kept in ARCHIVE_DIR/games.json (the archive branch in GitHub Actions) so each game's box score is downloaded once.
# The site's model check replays these games; starters feed the minutes projection.
BACK_DAYS = int(os.environ.get('BACKTEST_DAYS', '60'))
ARCHIVE = os.environ.get('ARCHIVE_DIR', 'archive')
GCACHE = os.path.join(ARCHIVE, 'games.json')
try: gcache = json.load(open(GCACHE, encoding='utf-8'))
except Exception: gcache = {'days': {}, 'games': {}}
if not gcache['games']:   # first run: reuse what an older data.json already has
    try:
        for g in json.load(open(OUT, encoding='utf-8')).get('recent', []): gcache['games'][g['id']] = g
    except Exception: pass
def past_events(d):
    try: return d, get(f'{ESPN}/site/v2/sports/basketball/nba/scoreboard?dates={d}').get('events', [])
    except Exception: return d, None
past_days = [(d0 - datetime.timedelta(days=i)).strftime('%Y%m%d') for i in range(1, BACK_DAYS + 1)]
settled = (d0 - datetime.timedelta(days=2)).strftime('%Y%m%d')   # days this old won't change any more
need = [d for d in past_days if not (d < settled and d in gcache['days'])]
with cf.ThreadPoolExecutor(8) as ex:
    fetched = list(ex.map(past_events, need))
past = [e for _, evs in fetched if evs for e in evs] + list(today['events'])
# Shot zones from the play-by-play. ESPN's court is 50 ft wide with the basket at (25, 1).
# Each zone keeps [attempts, makes]: rim (<4 ft), short (4-14 ft), mid-range two, three, free throws.
ZONES = ('rim', 'short', 'mid', 'three', 'ft')
def shot_zones(s):
    team_side = {str(c['team']['id']): c['homeAway'] for c in s.get('header', {}).get('competitions', [{}])[0].get('competitors', [])}
    per, side = {}, {'away': [0] * 10, 'home': [0] * 10}
    for p in s.get('plays', []):
        if not p.get('shootingPlay'): continue
        pa = p.get('pointsAttempted'); c = p.get('coordinate') or {}; who = (p.get('participants') or [{}])[0].get('athlete', {}).get('id')
        if pa == 1: z = 4
        elif pa == 3: z = 3
        elif pa == 2:
            x, y = c.get('x'), c.get('y')
            if x is None or abs(x) > 100: continue   # no location recorded
            dist = ((x - 25) ** 2 + (y - 1) ** 2) ** .5
            z = 0 if dist < 4 else 1 if dist < 14 else 2
        else: continue
        made = 1 if p.get('scoringPlay') else 0
        for arr in (per.setdefault(who, [0] * 10) if who else None, side.get(team_side.get(str((p.get('team') or {}).get('id'))))):
            if arr is not None: arr[2 * z] += 1; arr[2 * z + 1] += made
    return per, side
def box(e):
    g = gcache['games'].get(e['id'])
    if g and g.get('total') is not None and 'st' in g and 'z' in g: return g
    c = e['competitions'][0]; t = {x['homeAway']: x for x in c['competitors']}
    g = {'id': e['id'], 'day': et_day(e['date']), 'away': t['away']['team']['abbreviation'], 'home': t['home']['team']['abbreviation'],
         'as': int(t['away'].get('score') or 0), 'hs': int(t['home'].get('score') or 0), 'total': None, 'spreadHome': None}
    try:
        s = get(f'{ESPN}/site/v2/sports/basketball/nba/summary?event={e["id"]}')
        pc = next((x for x in s.get('pickcenter', []) if x.get('overUnder') is not None), None)
        if pc: g['total'] = pc.get('overUnder'); g['spreadHome'] = pc.get('spread')
        g['st'] = [a['athlete']['id'] for tm_ in s.get('boxscore', {}).get('players', []) for a in (tm_.get('statistics') or [{}])[0].get('athletes', []) if a.get('starter')]
        per, side = shot_zones(s)
        if sum(side['away']) and sum(side['home']): g['z'] = per; g['za'] = side['away']; g['zh'] = side['home']
    except Exception: pass
    return g
done_ev = [e for e in past if ((e.get('status') or {}).get('type') or {}).get('state') == 'post']
with cf.ThreadPoolExecutor(10) as ex:
    for g in ex.map(box, done_ev):
        if g['as'] and g['hs']: gcache['games'][g['id']] = g
for d, evs in fetched:
    if evs is not None and d < settled: gcache['days'][d] = [e['id'] for e in evs]
oldest = past_days[-1]
# games cached before shot zones existed: fetch just their play-by-play once
def add_zones(g):
    try:
        per, side = shot_zones(get(f'{ESPN}/site/v2/sports/basketball/nba/summary?event={g["id"]}'))
        if sum(side['away']) and sum(side['home']): g['z'] = per; g['za'] = side['away']; g['zh'] = side['home']
        else: g['z'] = {}   # no play-by-play for this game: don't ask again
    except Exception: pass
with cf.ThreadPoolExecutor(10) as ex:
    list(ex.map(add_zones, [g for g in gcache['games'].values() if g['day'] >= oldest and 'z' not in g]))
recent = sorted((g for g in gcache['games'].values() if g['day'] >= oldest), key=lambda g: g['day'])
starters = {g['id']: set(g.get('st') or []) for g in recent}
# Shot zones are always saved in the archive. They only go into data.json with SHOT_ZONES=1: the zone matchup in
# sim.js (PARAMS.zone / zone3) didn't beat the model without it (tested Dec 2 2026), so phones don't download them.
WITH_ZONES = os.environ.get('SHOT_ZONES') == '1'
pzones = {g['id']: g['z'] for g in recent if g.get('z')} if WITH_ZONES else {}
os.makedirs(ARCHIVE, exist_ok=True)
json.dump(gcache, open(GCACHE, 'w', encoding='utf-8'), separators=(',', ':'), sort_keys=True)
print(len(recent), 'finished games,', sum(g['total'] is not None for g in recent), 'with closing lines,', sum(bool(g.get('st')) for g in recent), 'with starters,', sum(bool(g.get('z')) for g in recent), 'with shot zones')
recent = [{k: v for k, v in g.items() if k not in ('st', 'z') and (WITH_ZONES or k not in ('za', 'zh'))} for g in recent]

# --- Standings / team ratings
st = load('standings.json'); teams = {}
for conf in st['children']:
    for en in conf['standings']['entries']:
        a = en['team']['abbreviation']; s = {x['name']: x for x in en['stats']}
        v = lambda k: s.get(k, {}).get('value')
        d = lambda k: s.get(k, {}).get('displayValue')
        teams[a] = {'abbr': a, 'name': en['team']['displayName'], 'id': en['team'].get('id'),
                    'logo': (en['team'].get('logos') or [{}])[0].get('href'), 'conf': conf['abbreviation'] if 'abbreviation' in conf else conf['name'],
                    'w': v('wins'), 'l': v('losses'), 'ppg': v('avgPointsFor'), 'oppg': v('avgPointsAgainst'),
                    'diff': v('differential'), 'streak': d('streak'), 'home': d('Home') or d('home'), 'road': d('Road') or d('road'),
                    'l10': d('Last Ten Games') or d('lasttengames')}
# rank defense
for i, t in enumerate(sorted(teams.values(), key=lambda t: t['oppg'] or 999)): t['defRank'] = i + 1
for i, t in enumerate(sorted(teams.values(), key=lambda t: -(t['ppg'] or 0))): t['offRank'] = i + 1

# --- Injuries
inj = load('injuries.json'); injuries = []
for t in inj.get('injuries', []):
    for it in t.get('injuries', []):
        ath = it.get('athlete', {})
        ab = ath.get('team', {}).get('abbreviation') or ''
        injuries.append({'team': ab, 'player': ath.get('displayName'), 'status': it.get('status'),
                         'detail': (it.get('shortComment') or '')[:220], 'date': it.get('date')})

# --- Season stats
pl = load('stats.json')['athletes']
try: pl += get(STATS + '&page=2')['athletes']
except Exception as ex: print('page2 fail', ex)
cats = {c['name']: c['names'] for c in load('stats.json')['categories']}
players = []
for a in pl:
    row = {}
    for c in a['categories']:
        for n, val in zip(cats[c['name']], c['values']): row[n] = val
    at = a['athlete']
    players.append({'id': at['id'], 'name': at['displayName'], 'team': at.get('teamShortName'), 'pos': (at.get('position') or {}).get('abbreviation'),
                    'img': (at.get('headshot') or {}).get('href'), 'age': at.get('age'), 'debut': at.get('debutYear'),
                    'gp': row.get('gamesPlayed'), 'min': row.get('avgMinutes'), 'pts': row.get('avgPoints'), 'reb': row.get('avgRebounds'),
                    'ast': row.get('avgAssists'), 'tpm': row.get('avgThreePointFieldGoalsMade'), 'stl': row.get('avgSteals'), 'blk': row.get('avgBlocks'),
                    'tov': row.get('avgTurnovers'), 'fgp': row.get('fieldGoalPct'), 'tpp': row.get('threePointFieldGoalPct'), 'ftp': row.get('freeThrowPct'),
                    'dd': row.get('doubleDouble'), 'td': row.get('tripleDouble')})
players = [p for p in players if (p['gp'] or 0) >= 5]

# --- Game logs for everyone on tonight's teams: full current season + last season's games vs tonight's opponent
season = (RAW['stats.json'].get('currentSeason') or {}).get('year')
opp_of = {}
for g in games:
    if g['state'] == 'post': continue
    for me, them in ((g['away']['abbr'], g['home']['abbr']), (g['home']['abbr'], g['away']['abbr'])):
        opp_of.setdefault(me, them)
targets = [p for p in players if p['team'] in playing]
GL = 'https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes/{}/gamelog'
def parse_log(j, pid=None):
    names = j['names']; evmeta = j.get('events', {}); out = []
    for stype in j.get('seasonTypes', []):
        if 'Regular' not in stype.get('displayName', ''): continue
        for cat in stype.get('categories', []):
            for ev in cat.get('events', []):
                s = dict(zip(names, ev['stats'])); m = evmeta.get(ev['eventId'], {})
                fgm, fga = map(int, s['fieldGoalsMade-fieldGoalsAttempted'].split('-'))
                tpm, tpa = map(int, s['threePointFieldGoalsMade-threePointFieldGoalsAttempted'].split('-'))
                ftm, fta = map(int, s['freeThrowsMade-freeThrowsAttempted'].split('-'))
                gd = m.get('gameDate', '')
                try: dloc = (datetime.datetime.fromisoformat(gd.replace('Z', '+00:00')) + datetime.timedelta(hours=ET_OFF)).strftime('%Y-%m-%d')
                except Exception: dloc = gd[:10]
                out.append({'d': dloc, 'opp': m.get('opponent', {}).get('abbreviation'), 'at': m.get('atVs'),
                            'res': m.get('gameResult'), 'score': m.get('score'), 'min': int(float(s['minutes'] or 0)),
                            'pts': int(s['points']), 'reb': int(s['totalRebounds']), 'ast': int(s['assists']),
                            'tpm': tpm, 'tpa': tpa, 'fgm': fgm, 'fga': fga, 'ftm': ftm, 'fta': fta,
                            'stl': int(s['steals']), 'blk': int(s['blocks']), 'tov': int(s['turnovers']), 'pf': int(s['fouls'])})
                if pid and starters.get(ev['eventId']): out[-1]['st'] = 1 if pid in starters[ev['eventId']] else 0
                if pid and pid in pzones.get(ev['eventId'], {}): out[-1]['z'] = pzones[ev['eventId']][pid]
    out.sort(key=lambda x: x['d'], reverse=True)
    return out
def gl(p):
    cur, h2h, prev = [], [], None
    try: cur = parse_log(get(GL.format(p['id'])), p['id'])
    except Exception: pass
    opp = opp_of.get(p['team'])
    if season:
        try:
            last = parse_log(get(GL.format(p['id']) + f'?season={season - 1}'))
            if opp: h2h = [g for g in last if g['opp'] == opp]
            # last season's averages, a starting point for the sim while this season's sample is small
            pl_ = [g for g in last if g['min'] > 0]
            if len(pl_) >= 10:
                prev = {'gp': len(pl_), **{k: round(sum(g[k] for g in pl_) / len(pl_), 2) for k in ('min', 'pts', 'reb', 'ast', 'tpm', 'stl', 'blk')}}
        except Exception: pass
    return p['id'], (cur, h2h, prev)
with cf.ThreadPoolExecutor(10) as ex:
    logs = dict(ex.map(gl, targets))
for p in players:
    if p['id'] in logs:
        cur, h2h, prev = logs[p['id']]
        if cur: p['log'] = cur
        if h2h: p['h2hPrev'] = h2h
        if prev: p['prev'] = prev

# --- Defense vs stat: how much each team gives up compared with what its opponents usually produce.
# For every logged game we compare the player's actual stat with his season per-minute rate x minutes played,
# then add it up per opponent. 1.05 = opponents get 5% more than normal. Shrunk toward 1 for small samples.
DVP_STATS = ('pts', 'reb', 'ast', 'tpm', 'stl', 'blk', 'tov')
acc = {}
for p in players:
    L = [g for g in p.get('log', []) if g['min'] > 0]
    mins = sum(g['min'] for g in L)
    if len(L) < 5 or mins < 100: continue
    rate = {s: sum(g[s] for g in L) / mins for s in DVP_STATS}
    for g in L:
        if not g['opp'] or g['min'] < 10: continue
        a = acc.setdefault(g['opp'], {'dates': set(), **{s: [0.0, 0.0] for s in DVP_STATS}})
        a['dates'].add(g['d'])
        for s in DVP_STATS:
            a[s][0] += g[s]; a[s][1] += rate[s] * g['min']
raw = {}
for ab, a in acc.items():
    if ab not in teams: continue
    n = len(a['dates'])
    raw[ab] = {s: 1 + ((a[s][0] / a[s][1]) - 1) * n / (n + 15) if a[s][1] else 1 for s in DVP_STATS}
    teams[ab]['dvpN'] = n
for s in DVP_STATS:  # re-centre so the league average is exactly 1
    mean = sum(r[s] for r in raw.values()) / max(1, len(raw))
    for ab, r in raw.items(): teams[ab].setdefault('dvp', {})[s] = round(r[s] / mean, 3)

data = {'generated': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'), 'slateDate': day, 'days': days,
        'source': 'ESPN public data; odds from ' + ((games[0].get('odds') or {}).get('book') or 'n/a' if games else 'n/a'),
        'games': games, 'recent': recent, 'teams': teams, 'injuries': [i for i in injuries if i['team'] in playing] or injuries, 'players': players}
json.dump(data, open(OUT, 'w', encoding='utf-8'), separators=(',', ':'))
print(len(games), 'games', len(players), 'players', len(logs), 'logs', len(data['injuries']), 'injuries', os.path.getsize(OUT))
