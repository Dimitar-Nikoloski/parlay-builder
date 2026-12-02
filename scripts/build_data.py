"""Step 1: tonight's games, DraftKings lines, standings, injuries, player stats and game logs (ESPN).
Usage: python scripts/build_data.py site/data.json   (set SLATE_DATE=YYYYMMDD to pick another day)"""
import json, sys, os, datetime, urllib.request, concurrent.futures as cf
OUT = sys.argv[1] if len(sys.argv) > 1 else 'site/data.json'
def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': '*/*'})
    return json.load(urllib.request.urlopen(req, timeout=30))

ROLLOVER_HOUR = 23   # at 11pm Eastern the site moves on to the next day's games

def us_eastern_now():
    now = datetime.datetime.now(datetime.timezone.utc)
    y = now.year  # US DST: second Sunday of March to first Sunday of November, 2am local
    mar = datetime.datetime(y, 3, 8, 7, tzinfo=datetime.timezone.utc); mar += datetime.timedelta(days=(6 - mar.weekday()) % 7)
    nov = datetime.datetime(y, 11, 1, 6, tzinfo=datetime.timezone.utc); nov += datetime.timedelta(days=(6 - nov.weekday()) % 7)
    off = -4 if mar <= now < nov else -5
    return now + datetime.timedelta(hours=off)

def us_eastern_today():
    """The slate to show: today's games until 11pm Eastern, then tomorrow's."""
    et = us_eastern_now()
    if et.hour >= ROLLOVER_HOUR: et += datetime.timedelta(days=1)
    return et.strftime('%Y%m%d')

ESPN = 'https://site.api.espn.com/apis'
STATS = 'https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/statistics/byathlete?region=us&lang=en&contentorigin=espn&isqualified=false&limit=250&sort=offensive.avgPoints:desc'
day = os.environ.get('SLATE_DATE') or us_eastern_today()
RAW = {
    'today.json': get(f'{ESPN}/site/v2/sports/basketball/nba/scoreboard?dates={day}'),
    'standings.json': get(f'{ESPN}/v2/sports/basketball/nba/standings'),
    'injuries.json': get(f'{ESPN}/site/v2/sports/basketball/nba/injuries'),
    'stats.json': get(STATS + '&page=1'),
}
def load(n): return RAW[n]
print('slate date', day)

# --- Tonight's games
today = load('today.json')
games, playing = [], set()
for e in today['events']:
    c = e['competitions'][0]
    t = {x['homeAway']: x for x in c['competitors']}
    def tm(x):
        rec = next((r['summary'] for r in x.get('records', []) if r.get('type') in ('total', None) or r.get('name') == 'overall'), '')
        return {'abbr': x['team']['abbreviation'], 'name': x['team']['displayName'], 'record': rec}
    g = {'id': e['id'], 'date': e['date'], 'away': tm(t['away']), 'home': tm(t['home'])}
    o = (c.get('odds') or [{}])[0]
    if o:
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
    games.append(g); playing |= {g['away']['abbr'], g['home']['abbr']}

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
for g in games: opp_of[g['away']['abbr']] = g['home']['abbr']; opp_of[g['home']['abbr']] = g['away']['abbr']
targets = [p for p in players if p['team'] in playing]
GL = 'https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes/{}/gamelog'
def parse_log(j):
    names = j['names']; evmeta = j.get('events', {}); out = []
    for stype in j.get('seasonTypes', []):
        if 'Regular' not in stype.get('displayName', ''): continue
        for cat in stype.get('categories', []):
            for ev in cat.get('events', []):
                s = dict(zip(names, ev['stats'])); m = evmeta.get(ev['eventId'], {})
                fgm, fga = map(int, s['fieldGoalsMade-fieldGoalsAttempted'].split('-'))
                tpm, tpa = map(int, s['threePointFieldGoalsMade-threePointFieldGoalsAttempted'].split('-'))
                ftm, fta = map(int, s['freeThrowsMade-freeThrowsAttempted'].split('-'))
                out.append({'d': m.get('gameDate', '')[:10], 'opp': m.get('opponent', {}).get('abbreviation'), 'at': m.get('atVs'),
                            'res': m.get('gameResult'), 'score': m.get('score'), 'min': int(float(s['minutes'] or 0)),
                            'pts': int(s['points']), 'reb': int(s['totalRebounds']), 'ast': int(s['assists']),
                            'tpm': tpm, 'tpa': tpa, 'fgm': fgm, 'fga': fga, 'ftm': ftm, 'fta': fta,
                            'stl': int(s['steals']), 'blk': int(s['blocks']), 'tov': int(s['turnovers']), 'pf': int(s['fouls'])})
    out.sort(key=lambda x: x['d'], reverse=True)
    return out
def gl(p):
    cur, h2h = [], []
    try: cur = parse_log(get(GL.format(p['id'])))
    except Exception: pass
    opp = opp_of.get(p['team'])
    if season and opp:
        try: h2h = [g for g in parse_log(get(GL.format(p['id']) + f'?season={season - 1}')) if g['opp'] == opp]
        except Exception: pass
    return p['id'], (cur, h2h)
with cf.ThreadPoolExecutor(10) as ex:
    logs = dict(ex.map(gl, targets))
for p in players:
    if p['id'] in logs:
        cur, h2h = logs[p['id']]
        if cur: p['log'] = cur
        if h2h: p['h2hPrev'] = h2h

data = {'generated': today.get('day', {}).get('date'), 'slateDate': day,
        'source': 'ESPN public data; odds from ' + ((games[0].get('odds') or {}).get('book') or 'n/a' if games else 'n/a'),
        'games': games, 'teams': teams, 'injuries': [i for i in injuries if i['team'] in playing] or injuries, 'players': players}
json.dump(data, open(OUT, 'w', encoding='utf-8'), separators=(',', ':'))
print(len(games), 'games', len(players), 'players', len(logs), 'logs', len(data['injuries']), 'injuries', os.path.getsize(OUT))
