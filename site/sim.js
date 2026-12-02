/* SWISH list simulation engine, shared by the site (index.html) and the nightly backtest (scripts/backtest.js).

   simulate() plays one game N times:
   - Team scoring is anchored to an expected score per team (from the books' total and spread).
   - Minutes come from recent games; minutes of players ruled out go to their teammates; blowouts bench starters.
   - Per-minute rates blend recent form with the season; the opponent's defense-vs-stat adjusts boards, assists, threes.
   - Shared draws (pace, team shooting night) and shot sharing between teammates make legs from one game move together.

   backtest() replays finished games as of the morning of each game and scores the simulation against what happened.
   fitCalibration() turns that into a small correction the site applies to every simulated chance. */
(function (root) {
  "use strict";
  const ST = ["pts", "reb", "ast", "tpm", "stl", "blk"];

  /* ---------- random numbers (seeded, so the same data gives the same numbers) ---------- */
  function rngOf(seed) {
    let a = 0; for (const c of String(seed)) a = (Math.imul(a ^ c.charCodeAt(0), 2654435761) >>> 0);
    return () => { a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296 };
  }
  function mkNorm(r) {
    let sp = null;
    return () => { if (sp != null) { const v = sp; sp = null; return v } let u, v, s; do { u = r() * 2 - 1; v = r() * 2 - 1; s = u * u + v * v } while (!s || s >= 1); const k = Math.sqrt(-2 * Math.log(s) / s); sp = v * k; return u * k };
  }
  function gammaDraw(k, r, nz) {
    if (k < 1) return gammaDraw(k + 1, r, nz) * Math.pow(r(), 1 / k);
    const d = k - 1 / 3, c = 1 / Math.sqrt(9 * d);
    for (;;) { let x, v; do { x = nz(); v = 1 + c * x } while (v <= 0); v = v * v * v; const u = r();
      if (u < 1 - 0.0331 * x * x * x * x || Math.log(u) < 0.5 * x * x + d * (1 - v + Math.log(v))) return d * v }
  }
  function poisDraw(l, r, nz) {
    if (!(l > 0)) return 0; if (l > 20) return Math.max(0, Math.round(l + Math.sqrt(l) * nz()));
    const L = Math.exp(-l); let k = 0, p = 1; do { k++; p *= r() } while (p > L); return k - 1;
  }
  // count with mean mu and variance phi*mu (negative binomial as a gamma-Poisson mix)
  function nbDraw(mu, phi, r, nz) { if (!(mu > 0)) return 0; if (phi <= 1.05) return poisDraw(mu, r, nz); return poisDraw(gammaDraw(mu / (phi - 1), r, nz) * (phi - 1), r, nz) }
  const isOutInj = i => !!i && /out|doubtful|suspen/i.test(i.status || "");

  /* Settings the model check tunes (scripts/backtest.js reports them; see tune() below). */
  // Tuned Dec 2 2026 on 263 replayed games (Oct-Dec): log loss 0.6346 -> 0.630. The wider spreads did most of it.
  // Then last season's rates as a starting point (prior 10, spreads back to 1.3): 0.6299 -> 0.6222, early and late games alike.
  // Last season's minutes made it worse (roles change), so priorMin stays 0.
  // The replay is now "live-like" (only players who also missed the team's previous game count as ruled out),
  // because the hindsight replay hid a lean toward unders: live, the sim gave overs 44% vs the books' 50%.
  // Live-like: log loss 0.6211 (0.6181 after the per-stat correction, which now lifts overs ~4 points).
  const PARAMS = {
    recW: 0.65,      // per-minute rates: weight on the last 20 games (rest on the season)
    decay: 0.90,     // how fast older games fade in those 20
    minRecW: 0.50,   // minutes: weight on recent games (rest on the season average)
    minNoise: 0.22,  // game-to-game swing in minutes
    phiScale: 1.3,   // widens (>1) or narrows (<1) each stat's spread around its average
    share: 0.6,      // how strongly teammates' points pull against each other
    pace: 0.055, teamSh: 0.035,
    role: 1,         // 1 = project minutes from games in his current role (starter or bench)
    b2b: 0.04,       // starters lose this share of minutes on the second night of a back-to-back
    split: 1,        // 1 = when a teammate is ruled out, give his minutes to whoever picked them up before
    splitUse: 0,     // 1 = also raise their scoring rate by how they scored without him
    // Shot-zone matchup, off: on 263 games it scored slightly worse at every strength, and even on the
    // games after Nov 15 (when defense numbers settle). Retest later: build with SHOT_ZONES=1 and backtest.
    zone: 0,         // how far a player's 2s and free throws follow the opponent's points allowed in his zones
    zone3: 0,        // the same for threes
    prior: 10,       // last season's per-minute rates count as this many games of this season (fades as games pile up)
    priorMin: 0,     // the same for minutes
    // players projected for this many minutes or more always play unless ruled out. Before this, a starter back
    // from injury was dropped from whole simulated games (OG Anunoby: 20 projected minutes instead of 35).
    // Log loss 0.6222 -> 0.6155. Lower values score even better, but only because the replay marks every
    // benching as "ruled out" in hindsight; live, coach's-decision benchings of bench players aren't reported.
    availMin: 16,
    benchFirst: 1,   // 1 = minutes over 240 come mostly out of the bench's share
    minUp: 0,        // regulars' (20+ min) minutes raised by this share; tested 0.03-0.08, all worse (totals stay anchored, so rates just drop)
  };

  /* ---------- shot zones ----------
     Zone arrays are [att, made] x [rim, short (4-14 ft), mid-range two, three, free throw] (built by build_data.py).
     zoneDefense(): for every team, points allowed per game from each zone vs the league, from games before `day` only,
     shrunk toward 1 for small samples. zoneProfile(): where a player's points come from (his games before that day). */
  const ZV = [2, 2, 2, 3, 1], zoneCache = {};
  function zoneDefense(recent, day) {
    const d8 = String(day).replace(/-/g, ""), key = d8 + "|" + (recent || []).length;
    if (zoneCache[key]) return zoneCache[key];
    const acc = {}, lg = [0, 0, 0, 0, 0]; let lgN = 0;
    for (const g of recent || []) {
      if (!(g.day < d8) || !g.za || !g.zh) continue;
      for (const [t, allowed] of [[g.home, g.za], [g.away, g.zh]]) {
        const a = acc[t] = acc[t] || { n: 0, p: [0, 0, 0, 0, 0] }; a.n++; lgN++;
        for (let z = 0; z < 5; z++) { const pts = allowed[2 * z + 1] * ZV[z]; a.p[z] += pts; lg[z] += pts }
      }
    }
    const out = {};
    if (lgN) for (const [t, a] of Object.entries(acc)) {
      out[t] = a.p.map((p, z) => { const raw = lg[z] ? (p / a.n) / (lg[z] / lgN) : 1; return 1 + (raw - 1) * a.n / (a.n + 15) });
    }
    return zoneCache[key] = out;
  }
  function zoneProfile(p) {
    const L = (p.log || []).filter(g => g.z && g.min > 0).slice(0, 30); if (L.length < 5) return null;
    const pts = [0, 0, 0, 0, 0]; for (const g of L) for (let z = 0; z < 5; z++) pts[z] += g.z[2 * z + 1] * ZV[z];
    const two = pts[0] + pts[1] + pts[2] + pts[4]; return two >= 20 ? { two, pts } : null;
  }

  const dayBefore = d => { const t = new Date(d + "T12:00:00Z"); t.setUTCDate(t.getUTCDate() - 1); return t.toISOString().slice(0, 10) };
  /* how a player did in games a teammate missed vs games they both played (this season) */
  function withoutSplit(y, x) {
    const xd = new Set(x.log.filter(g => g.min > 0).map(g => g.d));
    const yl = y.log.filter(g => g.min > 0).slice(0, 45), wo = yl.filter(g => !xd.has(g.d)), w = yl.filter(g => xd.has(g.d));
    if (wo.length < 3 || w.length < 3) return null;
    const m = a => a.reduce((t, g) => t + g.min, 0) / a.length, r = a => a.reduce((t, g) => t + g.pts + 1.5 * g.ast, 0) / Math.max(1, a.reduce((t, g) => t + g.min, 0));
    return { n: wo.length, dMin: m(wo) - m(w), ratio: r(wo) / Math.max(1e-6, r(w)) };
  }

  /* one team's rotation: expected minutes, per-minute rates and how streaky each stat is.
     roster: players with .log (newest first), .min and season averages; dv: the opponent's defense-vs-stat;
     day: game date YYYY-MM-DD (for back-to-backs). */
  function simTeam(roster, dv, expPts, injOf, P, day) {
    dv = dv || {}; P = P || PARAMS;
    const dates = [...new Set(roster.flatMap(p => p.log.slice(0, 12).map(g => g.d)))].sort().reverse().slice(0, 10);
    const b2b = !!(day && dates[0] === dayBefore(day));
    const playedIn = (p, ds) => ds.length ? ds.filter(d => p.log.some(g => g.d === d && g.min > 0)).length / ds.length : 0;
    const ps = [], outs = []; let freed = 0;
    for (const p of roster) {
      const L0 = p.log.filter(g => g.min > 0), L = L0.slice(0, 20); if (L.length < 3) continue;
      // minutes: from recent games in the role he's in now (starting or off the bench), when that's known
      let Lm = L0.slice(0, 10); const role = L0[0].st;
      if (P.role && role != null) { const same = L0.slice(0, 15).filter(g => g.st === role); if (same.length >= 3) Lm = same.slice(0, 10) }
      let ws = 0, mw = 0; Lm.forEach((g, i) => { const w = Math.pow(.85, i); ws += w; mw += w * g.min });
      let mins = P.minRecW * mw / ws + (1 - P.minRecW) * (+p.min || mw / ws);
      // last season as a starting point: worth `prior` games, so it fades as this season's games pile up
      const pv = p.prev && +p.prev.min > 0 ? p.prev : null, nG = L0.length;
      if (pv && P.priorMin) mins = (nG * mins + P.priorMin * pv.min) / (nG + P.priorMin);
      if (b2b && mins >= 28) mins *= 1 - P.b2b;
      // regulars pick up the minutes of teammates who sit without warning (not on any report): on average a bit more
      if (P.minUp && mins >= 20) mins *= 1 + P.minUp;
      const inj = injOf(p);
      if (isOutInj(inj)) { const sh = playedIn(p, dates.slice(0, 5)); if (sh > 0) { freed += mins * sh; outs.push({ p, mins: mins * sh }) } continue }
      // deep bench guys sit some nights; anyone who played the last 3 is a regular
      // (rotation regulars who missed games were hurt or resting: the injury report covers that, so they always play)
      let avail = playedIn(p, dates); if (playedIn(p, dates.slice(0, 3)) === 1 || (P.availMin && mins >= P.availMin)) avail = 1;
      if (inj) avail *= 0.9;
      if (mins < 6 || avail < .3) continue;
      const rate = {}, phi = {}, w = L.map((g, i) => Math.pow(P.decay, i));
      for (const s of ST) {
        let a = 0, b = 0; L.forEach((g, i) => { a += w[i] * g[s]; b += w[i] * g.min });
        const rec = b ? a / b : 0, sea = +p.min ? (+p[s] || 0) / p.min : rec; rate[s] = P.recW * rec + (1 - P.recW) * sea;
        if (pv && P.prior) rate[s] = (nG * rate[s] + P.prior * (+pv[s] || 0) / pv.min) / (nG + P.prior);
        let v = 0, m = 0; L.forEach(g => { const e = rate[s] * g.min; v += (g[s] - e) ** 2; m += e });
        phi[s] = P.phiScale * Math.min(s === "pts" ? 6 : 3.5, Math.max(s === "pts" ? 1.6 : 1, m > 0 ? v / m : 1));
      }
      // shot-zone matchup: scale his 2s + free throws by what this defense allows in the zones he scores from
      // (the team total is re-anchored to the books below, so this mostly moves points between teammates)
      if ((P.zone || P.zone3) && dv.zone) { const pr = zoneProfile(p);
        if (pr) { const R = dv.zone, other = Math.max(0, rate.pts - 3 * rate.tpm);
          const mo = (pr.pts[0] * R[0] + pr.pts[1] * R[1] + pr.pts[2] * R[2] + pr.pts[4] * R[4]) / pr.two;
          rate.tpm *= Math.pow(R[3], P.zone3 || 0); rate.pts = 3 * rate.tpm + other * Math.pow(mo, P.zone || 0) } }
      ps.push({ p, mins, avail, rate, phi, inj });
    }
    // teammates ruled out who'd been playing: hand their minutes (and some usage) to whoever picked them up before
    if (freed > 0) {
      let left = freed;
      if (P.split) for (const x of outs) {
        if (x.mins < 15) continue;   // only real rotation players leave a hole worth modelling
        const adds = [];
        for (const q of ps) { const s = withoutSplit(q.p, x.p); if (!s) continue; const f = s.n / (s.n + 6);
          adds.push({ q, add: Math.max(0, s.dMin) * f, u: 1 + (s.ratio - 1) * f }) }
        const tot = adds.reduce((t, a) => t + a.add, 0), cap = tot > x.mins ? x.mins / tot : 1;   // never hand out more than he played
        for (const a of adds) { a.q.mins += a.add * cap; if (P.splitUse) { const u = Math.max(.92, Math.min(1.15, a.u)); a.q.rate.pts *= u; a.q.rate.ast *= u } }
        left -= tot * cap;
      }
      if (left > 0) { const tot = ps.reduce((t, q) => t + q.mins * q.avail, 0); for (const q of ps) q.mins += 0.8 * left * q.mins / tot }
      for (const q of ps) q.mins = Math.min(40, q.mins);
    }
    let sm = ps.reduce((t, q) => t + q.mins * q.avail, 0);
    // more projected minutes than a game has: real coaches cut the end of the bench, not the starters
    if (sm > 240 && P.benchFirst) {
      const over = sm - 240, W = ps.map(q => q.mins * q.avail * Math.max(0, 1 - q.mins / 40)), tw = W.reduce((a, b) => a + b, 0);
      if (tw > 0) ps.forEach((q, i) => { q.mins = Math.max(q.mins * 0.4, q.mins - over * W[i] / tw / q.avail) });
      sm = ps.reduce((t, q) => t + q.mins * q.avail, 0);
    }
    if (sm > 240) for (const q of ps) q.mins *= 240 / sm; sm = Math.min(240, sm);
    const cover = sm / 240, target = expPts * cover, S = ps.reduce((t, q) => t + q.rate.pts * q.mins * q.avail, 0);
    const k = S > 0 ? Math.max(.85, Math.min(1.18, target / S)) : 1;
    for (const q of ps) { q.rate.pts *= k; q.rate.tpm *= Math.sqrt(k) * (dv.tpm || 1); q.rate.ast *= Math.sqrt(k) * (dv.ast || 1);
      q.rate.reb *= dv.reb || 1; q.rate.stl *= dv.stl || 1; q.rate.blk *= dv.blk || 1 }
    return { ps, cover, k, freed, b2b };
  }

  /* ctx: {A, H, exp:{[A]:pts,[H]:pts}, ...anything else to keep}; rosters/dvp keyed by team (dvp = the OPPONENT's defense) */
  function simulate(ctx, rosters, dvp, injOf, seed, N, P) {
    P = P || PARAMS;
    const r = rngOf(seed), nz = mkNorm(r), TT = [ctx.A, ctx.H];
    const T = {}; for (const t of TT) T[t] = simTeam(rosters[t] || [], dvp[t], ctx.exp[t], injOf, P, ctx.day);
    const S = { ctx, N, T, pl: {}, score: { [ctx.A]: new Int16Array(N), [ctx.H]: new Int16Array(N) }, cache: {} };
    for (const t of TT) for (const q of T[t].ps) { const o = S.pl[q.p.id] = { q, team: t, min: new Float32Array(N) }; for (const s of ST) o[s] = new Int16Array(N) }
    for (let i = 0; i < N; i++) {
      const pace = 1 + P.pace * nz(), sh = { [ctx.A]: 1 + P.teamSh * nz(), [ctx.H]: 1 + P.teamSh * nz() };
      const latM = ctx.exp[ctx.H] * pace * sh[ctx.H] - ctx.exp[ctx.A] * pace * sh[ctx.A] + 6 * nz(), blow = Math.max(0, Math.abs(latM) - 12);
      for (const t of TT) {
        let sumX = 0, sumMu = 0, mt = 0, mExp = 0; const tm = T[t], ms = [], oth = [];
        for (const q of tm.ps) {
          mExp += q.mins * q.avail;
          if (q.avail < 1 && r() > q.avail) { ms.push(0); continue }   // didn't get in tonight
          let m = q.mins * (1 + P.minNoise * nz());
          if (blow) m *= q.mins >= 28 ? 1 - Math.min(.3, blow * .012) : q.mins < 20 ? 1 + Math.min(.5, blow * .025) : 1;
          if (r() < 0.015) m *= 0.2 + 0.5 * r();                       // early exit: injury or foul trouble
          m = Math.max(0, m); ms.push(m); mt += m;
        }
        const mf = mt > 0 ? mExp / mt : 1;  // a team only has 240 minutes: blowouts and exits move minutes, not add them
        tm.ps.forEach((q, j) => {
          const o = S.pl[q.p.id], m = Math.min(46, ms[j] * mf); o.min[i] = m;
          for (const s of ST) { if (s === "pts") continue; let mu = q.rate[s] * m * pace; if (s === "ast" || s === "tpm") mu *= sh[t]; o[s][i] = nbDraw(mu, q.phi[s], r, nz) }
          // points = threes + everything else, so a big shooting night shows up in both
          const mu = Math.max(0, q.rate.pts - 3 * q.rate.tpm) * m * pace * sh[t], x = nbDraw(mu, q.phi.pts, r, nz); oth.push(x); sumX += x; sumMu += mu;
        });
        // teammates share shots: a team-wide hot or cold draw gets pulled back, so one guy's big night eats into the others'
        tm.ps.forEach(q => { const o = S.pl[q.p.id]; sumX += 3 * o.tpm[i]; sumMu += 3 * q.rate.tpm * o.min[i] * pace * sh[t] });
        const f = sumX > 0 ? 1.007 * Math.pow(sumMu / sumX, P.share) : 1; let tot = 0;  // 1.007 undoes the small drag this pull-back adds
        tm.ps.forEach((q, j) => { const o = S.pl[q.p.id]; o.pts[i] = Math.max(3 * o.tpm[i], Math.round((3 * o.tpm[i] + oth[j]) * f)); tot += o.pts[i] });
        S.score[t][i] = Math.max(60, Math.round(tot + ctx.exp[t] * (1 - tm.cover) * pace * sh[t] + 2 * nz()));
      }
    }
    return S;
  }

  /* ---------- reading results ---------- */
  function simArr(o, s) {
    if (o[s]) return o[s]; const N = o.pts.length, a = new Int16Array(N);
    const P = s === "pra" || s === "pr" || s === "pa", R = s === "pra" || s === "pr" || s === "ra", A = s === "pra" || s === "pa" || s === "ra";
    for (let i = 0; i < N; i++) a[i] = (P ? o.pts[i] : 0) + (R ? o.reb[i] : 0) + (A ? o.ast[i] : 0);
    return o[s] = a;
  }
  function lineProb(o, s, side, line) { const a = simArr(o, s); let c = 0; for (let i = 0; i < a.length; i++) if (side === "under" ? a[i] < line : a[i] > line) c++; return c / a.length }
  /* i => did this bet win in simulated game i (null if the sim can't judge it) */
  function hitFn(S, m) {
    if (!S || !m) return null;
    if (m.type === "prop") { const o = S.pl[m.pid]; if (!o) return null; const a = simArr(o, m.stat), ln = +m.line; return m.side === "under" ? i => a[i] < ln : i => a[i] > ln }
    const me = S.score[m.team], them = m.team && S.score[m.team === S.ctx.A ? S.ctx.H : S.ctx.A];
    if (m.type === "ml" && me) return i => me[i] > them[i] || (me[i] === them[i] && (i & 1));
    if (m.type === "spread" && me) return i => me[i] + (+m.line) > them[i];
    if (m.type === "total") { const a = S.score[S.ctx.A], h = S.score[S.ctx.H], ln = +m.line; return m.side === "under" ? i => a[i] + h[i] < ln : i => a[i] + h[i] > ln }
    return null;
  }
  function dist(o, s) {
    const a = Array.from(simArr(o, s)).sort((x, y) => x - y), n = a.length, q = f => a[Math.min(n - 1, Math.floor(f * n))];
    return { mean: a.reduce((t, x) => t + x, 0) / n, p10: q(.1), p25: q(.25), med: q(.5), p75: q(.75), p90: q(.9) };
  }

  /* ---------- calibration ----------
     cal = {group: {a, b}}: calibrated P(over) = sigmoid(a + b * logit(simulated P(over))). */
  const CAL_GROUP = s => s === "pts" || s === "reb" || s === "ast" || s === "tpm" ? s : s === "pra" || s === "pr" || s === "pa" || s === "ra" ? "combo" : null;
  const logit = p => { p = Math.min(.995, Math.max(.005, p)); return Math.log(p / (1 - p)) };
  const sigm = x => 1 / (1 + Math.exp(-x));
  function calibrate(cal, stat, side, p) {
    const c = cal && cal[CAL_GROUP(stat)]; if (!c || p == null) return p;
    if (side === "under") return 1 - sigm(c.a + c.b * logit(1 - p));
    return sigm(c.a + c.b * logit(p));
  }
  // logistic fit of outcome on logit(p) by Newton steps, kept to a modest correction
  function fitLogit(rows) {
    let a = 0, b = 1;
    for (let it = 0; it < 25; it++) {
      let ga = 0, gb = 0, haa = 0, hab = 0, hbb = 0;
      for (const [p, y] of rows) { const x = logit(p), q = sigm(a + b * x), w = q * (1 - q); ga += y - q; gb += (y - q) * x; haa += w; hab += w * x; hbb += w * x * x }
      const det = haa * hbb - hab * hab; if (!det) break;
      a += (hbb * ga - hab * gb) / det; b += (haa * gb - hab * ga) / det;
    }
    return { a: Math.max(-.6, Math.min(.6, a)), b: Math.max(.5, Math.min(1.5, b)) };
  }
  function fitCalibration(samples, minN) {
    const by = {}; for (const s of samples) { const g = CAL_GROUP(s.stat); if (g) (by[g] = by[g] || []).push([s.sim, s.hit]) }
    const out = {}; for (const [g, rows] of Object.entries(by)) if (rows.length >= (minN || 300)) { const f = fitLogit(rows); out[g] = { a: +f.a.toFixed(4), b: +f.b.toFixed(4), n: rows.length } }
    return out;
  }

  /* ---------- backtest ----------
     data: the site's data.json (players with full game logs, teams with dvp, recent finished games with closing lines).
     For each finished game: every player's log is cut to games before that day and his season averages are rebuilt
     from what's left, so the sim only knows what it would have known that morning. Players who didn't play are treated
     as ruled out (a stand-in for the pregame injury report). Lines are set like a book would: near his recent average,
     plus one line on each side to test the tails. */
  const ymdDash = d => d.length === 8 ? d.slice(0, 4) + "-" + d.slice(4, 6) + "-" + d.slice(6) : d;
  function asOf(p, day) {
    const log = (p.log || []).filter(g => g.d < day); if (!log.length) return null;
    const pl = log.filter(g => g.min > 0), n = pl.length || 1, avg = k => pl.reduce((t, g) => t + (+g[k] || 0), 0) / n;
    const q = { id: p.id, name: p.name, team: p.team, log, min: avg("min"), prev: p.prev }; for (const s of ST) q[s] = avg(s); return q;
  }
  function backtest(data, opt) {
    opt = opt || {}; const N = opt.N || 2000, P = opt.P || PARAMS, onProgress = opt.onProgress;
    const injHist = opt.injHist || {}, propHist = opt.propHist || {};
    let games = (data.recent || []).filter(g => g.total != null && g.spreadHome != null);
    if (opt.games) games = games.filter(opt.games);
    const samples = [], real = [], mins = [], gameRows = [], STATS = ["pts", "reb", "ast", "tpm", "pra"];
    let usedInj = 0;
    // Live-like replay (the default; liveLike:false for hindsight): without an archived injury report, only players
    // who also missed their team's previous game count as ruled out, roughly what a pregame report knows. Surprise
    // absences stay unknown, like on a real night. The hindsight replay knew exactly who sat, so the correction it
    // fitted missed that real nights' surprise absences hand extra minutes to whoever plays (the sim leaned under).
    const prevDay = {}, LIVE = opt.liveLike !== false;
    if (LIVE) { const byTeam = {}; for (const g of data.recent || []) for (const t of [g.home, g.away]) (byTeam[t] = byTeam[t] || []).push(ymdDash(g.day));
      for (const [t, ds] of Object.entries(byTeam)) { const s = [...new Set(ds)].sort(); s.forEach((d, i) => { prevDay[t + "|" + d] = s[i - 1] || null }) } }
    const norm =n => String(n || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[.'\u2019]/g, "").replace(/\s+(jr|sr|ii|iii|iv)$/, "").trim();
    games.forEach((g, gi) => {
      const day = ymdDash(g.day), A = g.away, H = g.home, rosters = { [A]: [], [H]: [] }, actual = {}, outs = new Set();
      // the pregame injury report, when the archive has it; otherwise "didn't play" stands in for it
      const ih = injHist[g.day] && injHist[g.day][g.id], rep = {};
      if (ih) { usedInj++; for (const i of ih.data || []) rep[norm(i.player)] = i }
      for (const p of data.players) {
        const row = (p.log || []).find(x => x.d === day && (x.opp === A || x.opp === H));
        let team = row ? (row.opp === A ? H : A) : (p.team === A || p.team === H ? p.team : null);
        if (!team) continue;
        const q = asOf(p, day); if (!q || q.log.length < 3) continue;
        const played = row && row.min > 0;
        if (ih) { const i = rep[norm(p.name)]; if (i) q._inj = i; if (!played && !i && !q.log.slice(0, 5).some(x => x.min > 0)) continue; rosters[team].push(q); if (played) actual[q.id] = row; continue }
        if (!played) { if (q.log.slice(0, 5).some(x => x.min > 0) && p.team === team) {
            const pd = LIVE && prevDay[team + "|" + day];
            if (!LIVE || !pd || !q.log.some(x => x.d === pd && x.min > 0)) outs.add(q.id);   // live-like: played last game, so nobody knew
            rosters[team].push(q) } continue }
        rosters[team].push(q); actual[q.id] = row;
      }
      if (rosters[A].filter(q => actual[q.id]).length < 6 || rosters[H].filter(q => actual[q.id]).length < 6) return;
      const margin = -(+g.spreadHome), total = +g.total;
      const ctx = { A, H, total, margin, day, exp: { [H]: (total + margin) / 2, [A]: (total - margin) / 2 } };
      const zd = zoneDefense(data.recent, g.day), dv = t => Object.assign({}, (data.teams[t] && data.teams[t].dvp) || {}, zd[t] ? { zone: zd[t] } : {});
      const injOf = ih ? (p => p._inj || null) : (p => outs.has(p.id) ? { status: "Out" } : null);
      const S = simulate(ctx, rosters, { [A]: dv(H), [H]: dv(A) }, injOf, "bt|" + g.id, N, P);
      let cov = 0, ov = 0; for (let i = 0; i < N; i++) { if (S.score[H][i] - S.score[A][i] > margin) cov++; if (S.score[H][i] + S.score[A][i] > total) ov++ }
      const realM = g.hs - g.as, realT = g.hs + g.as;
      gameRows.push({ id: g.id, day: g.day, A, H, total, margin, as: g.as, hs: g.hs,
        pCover: cov / N, cover: realM === margin ? null : realM > margin ? 1 : 0, pOver: ov / N, over: realT === total ? null : realT > total ? 1 : 0 });
      for (const [id, row] of Object.entries(actual)) {
        const o = S.pl[id]; if (!o) continue;
        let sm = 0; for (let i = 0; i < N; i++) sm += o.min[i];
        mins.push({ proj: sm / N, real: row.min, st: row.st });
        if (opt.detail) { const d = { id, day: g.day, team: o.team, k: S.T[o.team].k, avail: o.q.avail, projMin: sm / N, min: row.min, seasonPts: o.q.p.pts };
          for (const s of ["pts", "reb", "ast", "tpm"]) { const a = o[s]; let t = 0; for (let i = 0; i < N; i++) t += a[i]; d["sim_" + s] = t / N; const sorted = Array.from(a).sort((x, y) => x - y); d["med_" + s] = sorted[N >> 1]; d[s] = row[s] }
          opt.detail.push(d) }
        const q = o.q.p, L10 = q.log.filter(x => x.min > 0).slice(0, 10); if (L10.length < 5) continue;
        for (const s of STATS) {
          const v = x => s === "pra" ? x.pts + x.reb + x.ast : x[s], avg = L10.reduce((t, x) => t + v(x), 0) / L10.length;
          if (avg < (s === "tpm" ? 0.8 : s === "ast" || s === "reb" ? 1.5 : 4)) continue;   // books don't post lines this low
          const base = Math.max(0.5, Math.round(avg) - 0.5), step = Math.max(1, Math.round(avg * 0.25));
          for (const line of [base - step, base, base + step]) {
            if (line < 0.5) continue;
            const real_ = v(row); const h = L10.filter(x => v(x) > line).length;
            samples.push({ stat: s, line, main: line === base, sim: lineProb(o, s, "over", line), l10: (h + 1) / (L10.length + 2), hit: real_ > line ? 1 : 0 });
          }
        }
      }
      // the sportsbooks' real closing lines, when the archive has them
      const ph = propHist[g.day] && propHist[g.day][g.id];
      if (ph) for (const e of Object.values(ph.data || {})) {
        const o = S.pl[e.pid], row = actual[e.pid]; if (!o || !row || !e.o || !e.u) continue;
        const books = Object.keys(e.o).filter(k => e.u[k] != null && k !== "pm" && k !== "ks"); if (!books.length) continue;
        const dec = a => { a = +a; return a > 0 ? 1 + a / 100 : 1 + 100 / Math.abs(a) };
        const mkt = books.reduce((t, k) => { const po = 1 / dec(e.o[k]), pu = 1 / dec(e.u[k]); return t + po / (po + pu) }, 0) / books.length;
        const rv = e.stat === "pra" ? row.pts + row.reb + row.ast : e.stat === "pr" ? row.pts + row.reb : e.stat === "pa" ? row.pts + row.ast : e.stat === "ra" ? row.reb + row.ast : row[e.stat];
        if (rv == null || rv === +e.line) continue;
        const bo = Math.max(...Object.values(e.o).map(dec)), bu = Math.max(...Object.values(e.u).map(dec));
        real.push({ stat: e.stat, line: +e.line, sim: lineProb(o, e.stat, "over", +e.line), mkt, hit: rv > +e.line ? 1 : 0, bo, bu });
      }
      if (onProgress) onProgress(gi + 1, games.length);
    });
    return summarize(samples, gameRows, games.length, { real, mins, usedInj, P });
  }
  function scores(rows, key) {
    let br = 0, ll = 0; for (const r of rows) { const p = Math.min(.99, Math.max(.01, r[key])); br += (p - r.hit) ** 2; ll -= r.hit ? Math.log(p) : Math.log(1 - p) }
    return { brier: +(br / rows.length).toFixed(4), logloss: +(ll / rows.length).toFixed(4) };
  }
  function buckets(rows, key, yKey) {
    const B = []; for (let i = 0; i < 10; i++) B.push({ lo: i / 10, n: 0, p: 0, y: 0 });
    for (const r of rows) { const b = B[Math.min(9, Math.floor(r[key] * 10))]; b.n++; b.p += r[key]; b.y += r[yKey || "hit"] }
    return B.filter(b => b.n).map(b => ({ lo: b.lo, n: b.n, pred: +(b.p / b.n).toFixed(3), actual: +(b.y / b.n).toFixed(3) }));
  }
  // logistic regression of the outcome on logit(sim) and logit(market): how much weight each deserves
  function fitBlend(rows) {
    let w = [0, 0.5, 0.5];
    for (let it = 0; it < 30; it++) {
      const g = [0, 0, 0], Hm = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
      for (const r of rows) { const x = [1, logit(r.cal), logit(r.mkt)], q = sigm(w[0] + w[1] * x[1] + w[2] * x[2]), wt = q * (1 - q);
        for (let i = 0; i < 3; i++) { g[i] += (r.hit - q) * x[i]; for (let j = 0; j < 3; j++) Hm[i][j] += wt * x[i] * x[j] } }
      const d = solve3(Hm, g); if (!d) break; for (let i = 0; i < 3; i++) w[i] += d[i];
    }
    return { a: +w[0].toFixed(4), ws: +Math.max(0, w[1]).toFixed(4), wm: +Math.max(0, w[2]).toFixed(4) };
  }
  function solve3(A, b) {
    const M = A.map((r, i) => [...r, b[i]]);
    for (let c = 0; c < 3; c++) { let p = c; for (let r = c + 1; r < 3; r++) if (Math.abs(M[r][c]) > Math.abs(M[p][c])) p = r; [M[c], M[p]] = [M[p], M[c]]; if (Math.abs(M[c][c]) < 1e-12) return null;
      for (let r = 0; r < 3; r++) if (r !== c) { const f = M[r][c] / M[c][c]; for (let k = c; k < 4; k++) M[r][k] -= f * M[c][k] } }
    return [0, 1, 2].map(i => M[i][3] / M[i][i]);
  }
  function blendP(bl, cal, mkt) { return bl ? sigm(bl.a + bl.ws * logit(cal) + bl.wm * logit(mkt)) : cal }
  function summarize(samples, gameRows, nGames, extra) {
    extra = extra || {};
    if (!samples.length) return { generated: new Date().toISOString().slice(0, 16) + "Z", games: 0, gamesAvailable: nGames, props: 0, calibration: {} };
    const cal = fitCalibration(samples);
    for (const s of samples) s.cal = calibrate(cal, s.stat, "over", s.sim);
    const byStat = {};
    for (const st of ["pts", "reb", "ast", "tpm", "pra"]) {
      const rows = samples.filter(s => s.stat === st); if (!rows.length) continue;
      byStat[st] = { n: rows.length, hitRate: +(rows.reduce((t, r) => t + r.hit, 0) / rows.length).toFixed(3),
        sim: scores(rows, "sim"), cal: scores(rows, "cal"), l10: scores(rows, "l10"),
        meanSim: +(rows.reduce((t, r) => t + r.sim, 0) / rows.length).toFixed(3) };
    }
    const confident = th => { const rows = samples.filter(s => s.cal >= th || s.cal <= 1 - th); if (!rows.length) return null;
      const right = rows.filter(s => (s.cal >= th) === !!s.hit).length; return { n: rows.length, right: +(right / rows.length).toFixed(3) } };
    const gl = k => { const rows = gameRows.filter(r => r[k] != null).map(r => ({ x: r[k === "cover" ? "pCover" : "pOver"], hit: r[k] })); return rows.length ? { n: rows.length, ...scores(rows, "x"), buckets: buckets(rows, "x") } : null };
    // minutes: projected vs played
    const M = extra.mins || [], mm = rows => rows.length ? { n: rows.length, mae: +(rows.reduce((t, r) => t + Math.abs(r.proj - r.real), 0) / rows.length).toFixed(2), bias: +(rows.reduce((t, r) => t + r.proj - r.real, 0) / rows.length).toFixed(2) } : null;
    const minutes = M.length ? { all: mm(M), starters: mm(M.filter(r => r.st === 1)), bench: mm(M.filter(r => r.st === 0)) } : null;
    // real closing lines from the archive
    let realOut = null; const R = extra.real || [];
    if (R.length) {
      for (const r of R) r.cal = calibrate(cal, r.stat, "over", r.sim);
      const blend = R.length >= 300 ? fitBlend(R) : null;
      for (const r of R) r.blend = blendP(blend, r.cal, r.mkt);
      const edge = (key, th) => { let n = 0, w = 0, pl = 0;
        for (const r of R) { const p = r[key], eo = p - 1 / r.bo, eu = (1 - p) - 1 / r.bu;
          if (eo >= th) { n++; if (r.hit) { w++; pl += r.bo - 1 } else pl -= 1 } else if (eu >= th) { n++; if (!r.hit) { w++; pl += r.bu - 1 } else pl -= 1 } }
        return n ? { n, win: +(w / n).toFixed(3), roi: +(pl / n).toFixed(3) } : null };
      realOut = { n: R.length, sim: scores(R, "sim"), cal: scores(R, "cal"), mkt: scores(R, "mkt"), blend: blend ? scores(R, "blend") : null, blendFit: blend,
        edges: { cal5: edge("cal", .05), cal10: edge("cal", .10), blend3: blend ? edge("blend", .03) : null } };
    }
    return {
      generated: new Date().toISOString().slice(0, 16) + "Z",
      games: gameRows.length, gamesAvailable: nGames, props: samples.length,
      days: gameRows.length ? [gameRows[0].day, gameRows[gameRows.length - 1].day] : null,
      injuryReports: extra.usedInj || 0, params: extra.P || PARAMS,
      overall: { sim: scores(samples, "sim"), cal: scores(samples, "cal"), l10: scores(samples, "l10"), coin: { brier: 0.25 } },
      // only the line nearest his recent average: the hard one, closest to where books set theirs
      main: (() => { const m = samples.filter(s => s.main); return m.length ? { n: m.length, hitRate: +(m.reduce((t, r) => t + r.hit, 0) / m.length).toFixed(3), sim: scores(m, "sim"), cal: scores(m, "cal"), l10: scores(m, "l10") } : null })(),
      buckets: { sim: buckets(samples, "sim"), cal: buckets(samples, "cal"), l10: buckets(samples, "l10") },
      byStat, confident: { "60": confident(.6), "70": confident(.7), "80": confident(.8) },
      gameLines: { cover: gl("cover"), over: gl("over") }, minutes, real: realOut,
      calibration: cal, blend: realOut && realOut.n >= 500 ? realOut.blendFit : null,
    };
  }
  /* settings search: tries each setting a step up and down, keeps whatever lowers the raw sim's log loss */
  function tune(data, opt) {
    opt = opt || {}; let P = Object.assign({}, PARAMS, opt.start || {});
    const steps = opt.steps || { recW: .15, decay: .03, minRecW: .15, minNoise: .05, phiScale: .2, share: .15, b2b: .03 };
    const lims = { recW: [.2, 1], decay: [.8, 1], minRecW: [.3, 1], minNoise: [.02, .3], phiScale: [.6, 2], share: [0, 1], b2b: [0, .12] };
    const score = p => { const r = backtest(data, { N: opt.N || 500, P: p, games: opt.games }); return r.overall ? r.overall.sim.logloss : 9 };
    let best = score(P); const log = [{ P: Object.assign({}, P), ll: best }];
    for (let round = 0; round < (opt.rounds || 2); round++) for (const k of Object.keys(steps)) for (const dir of [1, -1]) {
      const v = +(P[k] + dir * steps[k]).toFixed(3); if (v < lims[k][0] || v > lims[k][1]) continue;
      const Q = Object.assign({}, P, { [k]: v }), s = score(Q); log.push({ k, v, ll: s });
      if (s < best - 1e-4) { best = s; P = Q; break }
    }
    return { P, ll: best, log };
  }
  const api = { ST, PARAMS, rngOf, mkNorm, nbDraw, simulate, simArr, lineProb, hitFn, dist, isOutInj, calibrate, fitCalibration, backtest, tune, asOf, blendP, zoneDefense, zoneProfile };
  root.SwishSim = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
