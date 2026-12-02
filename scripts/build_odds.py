"""Adds a normalized multi-source `markets` list to site/data.json.
Sources: DraftKings (via ESPN feed), FanDuel, Polymarket, Kalshi."""
import json, sys, re, unicodedata, urllib.request, collections, datetime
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

markets = [m for m in M.values() if m.get('game') and (m['type'] != 'prop' or m.get('player'))]
D['markets'] = markets
D['sources'] = {'dk': {'name': 'DraftKings', 'kind': 'book', 'ok': bool(log['dk']), 'note': 'Game lines via ESPN'},
                'fd': {'name': 'FanDuel', 'kind': 'book', 'ok': bool(log['fd'])},
                'pm': {'name': 'Polymarket', 'kind': 'exchange', 'ok': bool(log['pm']), 'note': 'Ask price'},
                'ks': {'name': 'Kalshi', 'kind': 'exchange', 'ok': bool(log['ks']), 'note': 'Ask price, before fees'},
                'hr': {'name': 'Hard Rock Bet', 'kind': 'book', 'ok': False, 'note': 'Blocks automated access'}}
D['oddsAt'] = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
json.dump(D, open(DATA, 'w', encoding='utf-8'), separators=(',', ':'))
print('prices by source', dict(log)); print('markets', len(markets), collections.Counter(m['type'] for m in markets))
multi = [m for m in markets if len(m['prices']) >= 3]; print('markets priced by 3+ sources', len(multi))
for m in multi[:6]: print(' ', m['label'], m['prices'])
print('unmatched prop players', sum(1 for m in markets if m['type'] == 'prop' and not m.get('pid')))
