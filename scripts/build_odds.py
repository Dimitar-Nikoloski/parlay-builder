"""Adds a normalized multi-source `markets` list to site/data.json.
Sources: DraftKings (via ESPN feed), FanDuel, Polymarket, Kalshi."""
import json, sys, os, re, unicodedata, urllib.request, urllib.parse, collections, datetime
DATA = sys.argv[1] if len(sys.argv) > 1 else 'site/data.json'
D = json.load(open(DATA, encoding='utf-8'))
UA = {'User-Agent': 'Mozilla/5.0', 'Accept': '*/*'}
def get(u): return json.load(urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30))
log = collections.Counter()

games = D['games']; teams = D['teams']
nick = {t['name'].split()[-1].lower(): a for a, t in teams.items()}   # "cavaliers" -> CLE
def team_abbr(name):
    return nick.get(name.strip().split()[-1].lower()) if name else None
def _ts(iso):
    try: return datetime.datetime.fromisoformat(str(iso).replace('Z', '+00:00')).timestamp()
    except Exception: return None
def game_for(a, b, when=None, day=None):
    """The not-yet-started game between a and b (nearest to `when` if the teams meet twice in the window).
    Started or finished games get no odds, so their props drop off the board at tip-off."""
    cands = [g for g in games if g.get('state', 'pre') == 'pre' and {g['away']['abbr'], g['home']['abbr']} == {a, b} and (day is None or g.get('day') == day)]
    if not cands: return None
    t = _ts(when) if when else None
    return min(cands, key=lambda g: abs(_ts(g['date']) - t)) if t else cands[0]
def norm(n):
    n = unicodedata.normalize('NFKD', n).encode('ascii', 'ignore').decode().lower()
    n = re.sub(r"[.'’]", '', n); n = re.sub(r'\s+(jr|sr|ii|iii|iv)$', '', n.strip())
    return re.sub(r'\s+', ' ', n)
espn_names = {norm(p['name']): p for p in D['players']}

M = {}   # key -> market
def add(key, src, american, **info):
    if american is None: return
    m = M.setdefault(key, dict(key=key, prices={}, **info))
    if src not in m['prices']: m['prices'][src] = int(american); log[src] += 1
def prob_to_am(p):
    if p <= 0 or p >= 1: return None
    return round(-100 * p / (1 - p)) if p >= 0.5 else round(100 * (1 - p) / p)
def pm_prices(bid, ask):
    """Return (yes_price, no_price) from a prediction-market book, or None for a side that's too thin."""
    try: bid, ask = float(bid or 0), float(ask or 0)
    except: return None, None
    if not ask or ask >= 0.99 or (ask - bid) > 0.12: return None, None
    return prob_to_am(ask), (prob_to_am(1 - bid) if bid > 0 else None)
def k_ml(g, a): return f"ml|{g['id']}|{a}"
def k_sp(g, a, line): return f"sp|{g['id']}|{a}|{line:+g}"
def k_tot(g, side, line): return f"tot|{g['id']}|{side}|{line:g}"
def k_prop(name, stat, side, line): return f"prop|{norm(name)}|{stat}|{side}|{line:g}"
def lbl_g(g): return f"{g['away']['abbr']} @ {g['home']['abbr']}"
def add_ml(g, a, src, am): add(k_ml(g, a), src, am, type='ml', game=g['id'], team=a, label=f"{a} moneyline", sub=lbl_g(g))
def add_sp(g, a, line, src, am): add(k_sp(g, a, line), src, am, type='spread', game=g['id'], team=a, line=line, label=f"{a} {line:+g}", sub=lbl_g(g) + ' spread')
def add_tot(g, side, line, src, am): add(k_tot(g, side, line), src, am, type='total', game=g['id'], side=side, line=line, label=f"{lbl_g(g)} {'Over' if side=='over' else 'Under'} {line:g}", sub='Game total')
SL = {'pts': 'Points', 'reb': 'Rebounds', 'ast': 'Assists', 'tpm': '3-Pointers', 'pra': 'Pts+Reb+Ast', 'pr': 'Pts+Reb', 'pa': 'Pts+Ast', 'ra': 'Reb+Ast', 'stl': 'Steals', 'blk': 'Blocks'}
def add_prop(name, stat, side, line, src, am, g=None, team=None):
    p = espn_names.get(norm(name)); disp = p['name'] if p else name
    team = team or (p and p['team'])
    if not g and team: g = next((x for x in games if team in (x['away']['abbr'], x['home']['abbr'])), None)
    add(k_prop(name, stat, side, line), src, am, type='prop', game=g and g['id'], player=disp, pid=p and p['id'], team=team, stat=stat, side=side, line=line,
        label=f"{disp} {'Over' if side=='over' else 'Under'} {line:g} {SL[stat]}", sub=(team or '') + (f" · {lbl_g(g)}" if g else ''))

# ---------- DraftKings (from ESPN scoreboard) ----------
for g in games:
    if g.get('state', 'pre') != 'pre': continue
    o = g.get('odds') or {}
    if not o: continue
    add_ml(g, g['home']['abbr'], 'dk', o.get('mlHome') and int(o['mlHome'])); add_ml(g, g['away']['abbr'], 'dk', o.get('mlAway') and int(o['mlAway']))
    if o.get('spreadHome'):
        add_sp(g, g['home']['abbr'], float(o['spreadHome']), 'dk', int(o['spreadHomeOdds'])); add_sp(g, g['away']['abbr'], float(o['spreadAway']), 'dk', int(o['spreadAwayOdds']))
    if o.get('total'):
        add_tot(g, 'over', float(o['total']), 'dk', int(o['overOdds'])); add_tot(g, 'under', float(o['total']), 'dk', int(o['underOdds']))

# ---------- FanDuel ----------
FDB = 'https://sbapi.nj.sportsbook.fanduel.com/api/'; AK = '_ak=FhMFpcPWXMeyZxOx'
fd_ok = True
try:
    page = get(FDB + f'content-managed-page?page=CUSTOM&customPageId=nba&pbHorizontal=false&{AK}&timezone=America%2FNew_York')['attachments']['events']
except Exception as e:
    print('FD page fail', e); page = {}; fd_ok = False
FD_SUFFIX = {'Points': 'pts', 'Rebounds': 'reb', 'Assists': 'ast', 'Made Threes': 'tpm', 'Threes': 'tpm', 'Pts + Reb + Ast': 'pra', 'Pts + Reb': 'pr', 'Pts + Ast': 'pa', 'Reb + Ast': 'ra', 'Steals': 'stl', 'Blocks': 'blk'}
unknown = collections.Counter()
for eid, ev in page.items():
    parts = ev['name'].split(' @ ')
    if len(parts) != 2: continue
    g = game_for(team_abbr(parts[0]), team_abbr(parts[1]), when=ev.get('openDate'))
    if not g: continue
    mk = {}
    for tab in ['', 'player-points', 'player-rebounds', 'player-assists', 'player-threes', 'player-combos']:
        try: mk.update(get(FDB + f'event-page?{AK}&eventId={eid}' + (f'&tab={tab}' if tab else ''))['attachments'].get('markets', {}))
        except Exception as e: print('FD tab fail', eid, tab, e)
    ou = [m for m in mk.values() if re.match(r'PLAYER_[A-Z]+_TOTAL_', m['marketType'])]
    rest = [m for m in mk.values() if m not in ou]
    for m in ou + rest:      # O/U first so it wins over milestone duplicates
        t = m['marketType']; rs = [r for r in m['runners'] if r.get('runnerStatus') == 'ACTIVE']
        am = lambda r: r['winRunnerOdds']['americanDisplayOdds']['americanOddsInt']
        if t == 'MONEY_LINE':
            for r in rs: add_ml(g, team_abbr(r['runnerName']), 'fd', am(r))
        elif t == 'MATCH_HANDICAP_(2-WAY)':
            for r in rs: add_sp(g, team_abbr(r['runnerName']), float(r['handicap']), 'fd', am(r))
        elif t == 'TOTAL_POINTS_(OVER/UNDER)':
            for r in rs: add_tot(g, r['runnerName'].lower(), float(r['handicap']), 'fd', am(r))
        elif re.match(r'PLAYER_[A-Z]+_TOTAL_', t):
            name, _, suf = m['marketName'].partition(' - ')
            stat = FD_SUFFIX.get(suf.strip())
            if not stat: unknown[suf] += 1; continue
            for r in rs:
                side = 'over' if r['runnerName'].endswith('Over') else 'under'
                add_prop(name, stat, side, float(r['handicap']), 'fd', am(r), g)
        else:
            mm = re.match(r'(?:TO_SCORE_(\d+)\+_POINTS|TO_RECORD_(\d+)\+_(REBOUNDS|ASSISTS)|(\d+)\+_MADE_THREES)$', t)
            if not mm: continue
            if mm.group(1): n, stat = int(mm.group(1)), 'pts'
            elif mm.group(2): n, stat = int(mm.group(2)), {'REBOUNDS': 'reb', 'ASSISTS': 'ast'}[mm.group(3)]
            else: n, stat = int(mm.group(4)), 'tpm'
            for r in rs: add_prop(r['runnerName'], stat, 'over', n - 0.5, 'fd', am(r), g)
if unknown: print('FD unknown prop names', unknown.most_common(10))

# ---------- Polymarket ----------
try:
    nba = next(s for s in get('https://gamma-api.polymarket.com/sports') if s['sport'] == 'nba')
    pev = []
    for off in (0, 50, 100):
        chunk = get(f"https://gamma-api.polymarket.com/events?series_id={nba['series']}&closed=false&limit=50&offset={off}&order=startDate&ascending=true")
        pev += chunk
        if len(chunk) < 50: break
except Exception as e:
    print('Polymarket fail', e); pev = []
PM_STAT = {'points': 'pts', 'rebounds': 'reb', 'assists': 'ast', 'threes': 'tpm', 'steals': 'stl', 'blocks': 'blk'}
for e in pev:
    tt = re.split(r'\s+vs\.?\s+', e.get('title', ''))
    if len(tt) != 2: continue
    g = game_for(team_abbr(tt[0]), team_abbr(tt[1]), when=e.get('endDate') or e.get('startDate'))
    if not g: continue
    for m in e.get('markets', []):
        if m.get('closed') or not m.get('active', True): continue
        typ = m.get('sportsMarketType'); outs = json.loads(m.get('outcomes') or '[]')
        yes, no = pm_prices(m.get('bestBid'), m.get('bestAsk'))
        if len(outs) != 2: continue
        if typ == 'moneyline':
            add_ml(g, team_abbr(outs[0]), 'pm', yes); add_ml(g, team_abbr(outs[1]), 'pm', no)
        elif typ == 'spreads':
            mm = re.search(r'\(([-+]?\d+(?:\.\d+)?)\)', m.get('question', ''))
            if not mm: continue
            ln = float(mm.group(1))
            add_sp(g, team_abbr(outs[0]), ln, 'pm', yes); add_sp(g, team_abbr(outs[1]), -ln, 'pm', no)
        elif typ == 'totals':
            mm = re.search(r'O/U (\d+(?:\.\d+)?)', m.get('question', ''))
            if not mm: continue
            ln = float(mm.group(1)); add_tot(g, 'over', ln, 'pm', yes); add_tot(g, 'under', ln, 'pm', no)
        elif typ in PM_STAT:
            q = m.get('question', ''); name = q.split(':')[0].strip(); mm = re.search(r'O/U (\d+(?:\.\d+)?)', q)
            if not mm: continue
            ln = float(mm.group(1))
            add_prop(name, PM_STAT[typ], 'over', ln, 'pm', yes, g); add_prop(name, PM_STAT[typ], 'under', ln, 'pm', no, g)

# ---------- Kalshi ----------
K2E = {'NYK': 'NY', 'GSW': 'GS', 'UTA': 'UTAH', 'SAS': 'SA', 'NOP': 'NO', 'WAS': 'WSH'}
def kteam(c): return K2E.get(c, c)
def kgame(codes, day=None):
    for i in (2, 3, 4):
        g = game_for(kteam(codes[:i]), kteam(codes[i:]), day=day)
        if g: return g
# Kalshi tags events with the US date, e.g. 26DEC01
KDAYS = {datetime.datetime.strptime(d, '%Y%m%d').strftime('%y%b%d').upper(): d for d in (D.get('days') or [D.get('slateDate')]) if d}
def kmarkets(series):
    out, cur = [], ''
    for _ in range(10):
        j = get(f'https://api.elections.kalshi.com/trade-api/v2/markets?series_ticker={series}&status=open&limit=1000' + (f'&cursor={cur}' if cur else ''))
        out += j['markets']; cur = j.get('cursor')
        if not cur: break
    return [m for m in out if m['event_ticker'].split('-')[1][:7] in KDAYS]
KSTAT = {'KXNBAPTS': 'pts', 'KXNBAREB': 'reb', 'KXNBAAST': 'ast', 'KXNBA3PT': 'tpm'}
for series in ['KXNBAGAME', 'KXNBASPREAD', 'KXNBATOTAL', *KSTAT]:
    try: ms = kmarkets(series)
    except Exception as e: print('Kalshi fail', series, e); continue
    for m in ms:
        tag = m['event_ticker'].split('-')[1]
        g = kgame(tag[7:], KDAYS.get(tag[:7]))
        if not g: continue
        yes, no = pm_prices(m.get('yes_bid_dollars'), m.get('yes_ask_dollars'))
        seg = m['ticker'].split('-')[-1]
        if series == 'KXNBAGAME':
            a = kteam(seg); other = g['home']['abbr'] if a == g['away']['abbr'] else g['away']['abbr']
            add_ml(g, a, 'ks', yes)   # each team has its own yes market; skip the "no" side to avoid double counting
        elif series == 'KXNBASPREAD':
            a = kteam(re.sub(r'\d+$', '', seg)); ln = float(m['floor_strike']); other = g['home']['abbr'] if a == g['away']['abbr'] else g['away']['abbr']
            add_sp(g, a, -ln, 'ks', yes); add_sp(g, other, ln, 'ks', no)
        elif series == 'KXNBATOTAL':
            ln = float(m['floor_strike']); add_tot(g, 'over', ln, 'ks', yes); add_tot(g, 'under', ln, 'ks', no)
        else:
            name = (m.get('yes_sub_title') or m.get('title', '')).split(':')[0].strip(); ln = float(m['floor_strike'])
            add_prop(name, KSTAT[series], 'over', ln, 'ks', yes, g); add_prop(name, KSTAT[series], 'under', ln, 'ks', no, g)


# ---------- SportsGameOdds (many sportsbooks in one feed) ----------
# The free plan allows 2,500 events a month, so the feed is pulled only a few times a day, for the
# next ~18 hours of games, and cached in site/sgo.json. Other runs reuse that cache (it is also
# published with the site, so GitHub runs read the previous copy back from the live site).
SGO_KEY = os.environ.get('SGO_API_KEY', '').strip()
SGO_CACHE = os.path.join(os.path.dirname(os.path.abspath(DATA)), 'sgo.json')
SGO_HOURS_ET = {11, 14, 17, 19, 21}          # pull at these Eastern hours (first run of the hour)
SGO_MONTH_BUDGET = 2300                      # stop pulling before the plan's 2,500/month cap
SGO_BOOKS = {'draftkings': ('dk', 'DraftKings'), 'fanduel': ('fd', 'FanDuel'), 'betmgm': ('mgm', 'BetMGM'),
             'caesars': ('czr', 'Caesars'), 'espnbet': ('espn', 'ESPN BET'), 'bovada': ('bov', 'Bovada'),
             'pointsbet': ('pb', 'PointsBet'), 'unibet': ('uni', 'Unibet'), 'williamhill': ('wh', 'William Hill'),
             'betrivers': ('br', 'BetRivers'), 'fanatics': ('fan', 'Fanatics'), 'hardrockbet': ('hr', 'Hard Rock Bet'),
             'betonline': ('bol', 'BetOnline'), 'mybookie': ('myb', 'MyBookie'), 'lowvig': ('lv', 'LowVig')}
SGO_STAT = {'points': 'pts', 'rebounds': 'reb', 'assists': 'ast', 'threePointersMade': 'tpm', 'steals': 'stl', 'blocks': 'blk',
            'points+rebounds+assists': 'pra', 'points+rebounds': 'pr', 'points+assists': 'pa', 'rebounds+assists': 'ra'}
def sgo_get(path, **params):
    q = urllib.parse.urlencode(params)
    req = urllib.request.Request(f'https://api.sportsgameodds.com/v2/{path}?{q}', headers={**UA, 'x-api-key': SGO_KEY})
    return json.load(urllib.request.urlopen(req, timeout=40))
def et_now():
    now = datetime.datetime.now(datetime.timezone.utc); y = now.year
    mar = datetime.datetime(y, 3, 8, 7, tzinfo=datetime.timezone.utc); mar += datetime.timedelta(days=(6 - mar.weekday()) % 7)
    nov = datetime.datetime(y, 11, 1, 6, tzinfo=datetime.timezone.utc); nov += datetime.timedelta(days=(6 - nov.weekday()) % 7)
    return now + datetime.timedelta(hours=-4 if mar <= now < nov else -5)
def sgo_load_cache():
    try: return json.load(open(SGO_CACHE, encoding='utf-8'))
    except Exception: pass
    url = os.environ.get('SGO_CACHE_URL')            # previous copy published with the live site
    if url:
        try: return get(url + ('&' if '?' in url else '?') + 't=' + str(int(datetime.datetime.now().timestamp())))
        except Exception as e: print('SGO cache download failed', e)
    return None
def sgo_trim(ev):
    """Keep only what the site uses: full-game moneyline, spread, total and the player props we show."""
    keep = {}
    for k, o in (ev.get('odds') or {}).items():
        if o.get('periodID') != 'game': continue
        bt, st, ent = o.get('betTypeID'), o.get('statID'), o.get('statEntityID')
        if not ((bt in ('ml', 'sp') and ent in ('home', 'away') and st == 'points') or (bt == 'ou' and ent == 'all' and st == 'points')
                or (bt == 'ou' and o.get('playerID') and st in SGO_STAT)): continue
        keep[k] = {x: o.get(x) for x in ('statID', 'statEntityID', 'betTypeID', 'sideID', 'playerID')}
        keep[k]['byBookmaker'] = {b: {x: d.get(x) for x in ('odds', 'spread', 'overUnder')} for b, d in (o.get('byBookmaker') or {}).items() if d.get('available')}
    pl = {pid: {'name': p.get('name')} for pid, p in (ev.get('players') or {}).items()}
    return {'eventID': ev.get('eventID'), 'startsAt': (ev.get('status') or {}).get('startsAt'),
            'teams': {h: {'long': ((ev.get('teams') or {}).get(h) or {}).get('names', {}).get('long')} for h in ('home', 'away')},
            'players': pl, 'odds': keep}
sgo, sgo_note = sgo_load_cache(), ''
et = et_now()
due = SGO_KEY and (os.environ.get('SGO_FORCE') == '1' or not sgo or (et.hour in SGO_HOURS_ET and et.minute < 10)
                   or (sgo and (datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(sgo['fetchedAt'].replace('Z', '+00:00'))).total_seconds() > 6 * 3600 and 10 <= et.hour <= 22))
if due:
    try:
        use = sgo_get('account/usage')['data']['rateLimits']['per-month']
        used = int(use.get('current-entities') or 0)
        if used >= SGO_MONTH_BUDGET:
            due = False; sgo_note = f'Monthly limit nearly used ({used}/{use.get("max-entities")}); showing the last pull'
            print('SGO skipped:', sgo_note)
    except Exception as e:
        print('SGO usage check failed', e)
if due:
    try:
        now = datetime.datetime.now(datetime.timezone.utc)
        params = dict(leagueID='NBA', oddsAvailable='true', started='false', limit=50,
                      startsBefore=(now + datetime.timedelta(hours=int(os.environ.get('SGO_WINDOW_H', '18')))).strftime('%Y-%m-%dT%H:%M:%SZ'))
        evs, cursor = [], None
        for _ in range(4):
            j = sgo_get('events', **params, **({'cursor': cursor} if cursor else {}))
            evs += j.get('data') or []; cursor = j.get('nextCursor')
            if not cursor: break
        sgo = {'fetchedAt': now.strftime('%Y-%m-%dT%H:%MZ'), 'events': [sgo_trim(e) for e in evs]}
        json.dump(sgo, open(SGO_CACHE, 'w', encoding='utf-8'), separators=(',', ':'))
        print('SGO pulled', len(evs), 'events')
    except Exception as e:
        print('SGO pull failed', e)
elif not SGO_KEY:
    print('SGO skipped: no SGO_API_KEY set')
sgo_books_seen, sgo_prop_srcs = {}, set()
for ev in (sgo or {}).get('events', []):
    ta = {h: team_abbr((ev['teams'].get(h) or {}).get('long')) for h in ('home', 'away')}
    g = game_for(ta['away'], ta['home'], when=ev.get('startsAt'))
    if not g: continue
    for o in ev['odds'].values():
        bt, side, ent = o['betTypeID'], o['sideID'], o['statEntityID']
        for book, d in o['byBookmaker'].items():
            src, nm = SGO_BOOKS.get(book, (book[:6], book.title()))
            try: am = int(str(d.get('odds')).replace('+', ''))
            except Exception: continue
            sgo_books_seen[src] = nm
            try:
                if bt == 'ml': add_ml(g, ta[ent], src, am)
                elif bt == 'sp': add_sp(g, ta[ent], float(d['spread']), src, am)
                elif bt == 'ou' and ent == 'all': add_tot(g, side, float(d['overUnder']), src, am)
                elif bt == 'ou' and o.get('playerID'):
                    add_prop((ev['players'].get(o['playerID']) or {}).get('name') or '', SGO_STAT[o['statID']], side, float(d['overUnder']), src, am, g)
                    sgo_prop_srcs.add(src)
            except (TypeError, ValueError, KeyError):
                continue

markets = [m for m in M.values() if m.get('game') and (m['type'] != 'prop' or m.get('player'))]
D['markets'] = markets
sgo_at = (sgo or {}).get('fetchedAt')
src_info = {'dk': {'name': 'DraftKings', 'kind': 'book'}, 'fd': {'name': 'FanDuel', 'kind': 'book'},
            'pm': {'name': 'Polymarket', 'kind': 'exchange', 'note': 'Ask price'},
            'ks': {'name': 'Kalshi', 'kind': 'exchange', 'note': 'Ask price, before fees'}}
for src, nm in sgo_books_seen.items():
    src_info.setdefault(src, {'name': nm, 'kind': 'book'})
    if src not in ('dk', 'fd'): src_info[src]['note'] = 'via SportsGameOdds'; src_info[src]['asOf'] = sgo_at
src_info['dk']['note'] = 'Game lines via ESPN' + (', props via SportsGameOdds' if 'dk' in sgo_prop_srcs else '')
for src, v in src_info.items(): v['ok'] = bool(log[src])
if 'hr' not in sgo_books_seen: src_info['hr'] = {'name': 'Hard Rock Bet', 'kind': 'book', 'ok': False, 'note': 'Not in the feed'}
D['sources'] = src_info
D['sgo'] = {'at': sgo_at, 'note': sgo_note, 'events': len((sgo or {}).get('events', []))}
D['oddsAt'] = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
json.dump(D, open(DATA, 'w', encoding='utf-8'), separators=(',', ':'))
print('prices by source', dict(log)); print('markets', len(markets), collections.Counter(m['type'] for m in markets))
multi = [m for m in markets if len(m['prices']) >= 3]; print('markets priced by 3+ sources', len(multi))
for m in multi[:6]: print(' ', m['label'], m['prices'])
print('unmatched prop players', sum(1 for m in markets if m['type'] == 'prop' and not m.get('pid')))
