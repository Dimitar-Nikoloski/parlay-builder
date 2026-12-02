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

  /* one team's rotation: expected minutes, per-minute rates and how streaky each stat is.
     roster: players with .log (newest first), .min and season averages; dv: the opponent's defense-vs-stat. */
  function simTeam(roster, dv, expPts, injOf) {
    dv = dv || {};
    const dates = [...new Set(roster.flatMap(p => p.log.slice(0, 12).map(g => g.d)))].sort().reverse().slice(0, 10);
    const playedIn = (p, ds) => ds.length ? ds.filter(d => p.log.some(g => g.d === d && g.min > 0)).length / ds.length : 0;
    const ps = []; let freed = 0;
    for (const p of roster) {
      const L = p.log.filter(g => g.min > 0).slice(0, 20); if (L.length < 3) continue;
      let ws = 0, mw = 0; L.slice(0, 10).forEach((g, i) => { const w = Math.pow(.85, i); ws += w; mw += w * g.min });
      let mins = 0.75 * mw / ws + 0.25 * (+p.min || mw / ws);
      const inj = injOf(p);
      if (isOutInj(inj)) { freed += mins * playedIn(p, dates.slice(0, 5)); continue }  // only minutes he'd actually been playing lately
      // deep bench guys sit some nights; anyone who played the last 3 is a regular
      let avail = playedIn(p, dates); if (playedIn(p, dates.slice(0, 3)) === 1) avail = 1;
      if (inj) avail *= 0.9;
      if (mins < 6 || avail < .3) continue;
      const rate = {}, phi = {}, w = L.map((g, i) => Math.pow(.93, i));
      for (const s of ST) {
        let a = 0, b = 0; L.forEach((g, i) => { a += w[i] * g[s]; b += w[i] * g.min });
        const rec = b ? a / b : 0, sea = +p.min ? (+p[s] || 0) / p.min : rec; rate[s] = 0.65 * rec + 0.35 * sea;
        let v = 0, m = 0; L.forEach(g => { const e = rate[s] * g.min; v += (g[s] - e) ** 2; m += e });
        phi[s] = Math.min(s === "pts" ? 6 : 3.5, Math.max(s === "pts" ? 1.6 : 1, m > 0 ? v / m : 1));
      }
      ps.push({ p, mins, avail, rate, phi, inj });
    }
    if (freed > 0) { const tot = ps.reduce((t, q) => t + q.mins * q.avail, 0); for (const q of ps) q.mins = Math.min(40, q.mins + 0.8 * freed * q.mins / tot) }
    let sm = ps.reduce((t, q) => t + q.mins * q.avail, 0); if (sm > 240) for (const q of ps) q.mins *= 240 / sm; sm = Math.min(240, sm);
    const cover = sm / 240, target = expPts * cover, S = ps.reduce((t, q) => t + q.rate.pts * q.mins * q.avail, 0);
    const k = S > 0 ? Math.max(.85, Math.min(1.18, target / S)) : 1;
    for (const q of ps) { q.rate.pts *= k; q.rate.tpm *= Math.sqrt(k) * (dv.tpm || 1); q.rate.ast *= Math.sqrt(k) * (dv.ast || 1);
      q.rate.reb *= dv.reb || 1; q.rate.stl *= dv.stl || 1; q.rate.blk *= dv.blk || 1 }
    return { ps, cover, k, freed };
  }

  /* ctx: {A, H, exp:{[A]:pts,[H]:pts}, ...anything else to keep}; rosters/dvp keyed by team (dvp = the OPPONENT's defense) */
  function simulate(ctx, rosters, dvp, injOf, seed, N) {
    const r = rngOf(seed), nz = mkNorm(r), TT = [ctx.A, ctx.H];
    const T = {}; for (const t of TT) T[t] = simTeam(rosters[t] || [], dvp[t], ctx.exp[t], injOf);
    const S = { ctx, N, T, pl: {}, score: { [ctx.A]: new Int16Array(N), [ctx.H]: new Int16Array(N) }, cache: {} };
    for (const t of TT) for (const q of T[t].ps) { const o = S.pl[q.p.id] = { q, team: t, min: new Float32Array(N) }; for (const s of ST) o[s] = new Int16Array(N) }
    for (let i = 0; i < N; i++) {
      const pace = 1 + 0.055 * nz(), sh = { [ctx.A]: 1 + 0.035 * nz(), [ctx.H]: 1 + 0.035 * nz() };
      const latM = ctx.exp[ctx.H] * pace * sh[ctx.H] - ctx.exp[ctx.A] * pace * sh[ctx.A] + 6 * nz(), blow = Math.max(0, Math.abs(latM) - 12);
      for (const t of TT) {
        let sumX = 0, sumMu = 0, mt = 0, mExp = 0; const tm = T[t], ms = [], oth = [];
        for (const q of tm.ps) {
          mExp += q.mins * q.avail;
          if (q.avail < 1 && r() > q.avail) { ms.push(0); continue }   // didn't get in tonight
          let m = q.mins * (1 + 0.1 * nz());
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
        const f = sumX > 0 ? 1.007 * Math.pow(sumMu / sumX, 0.6) : 1; let tot = 0;  // 1.007 undoes the small drag this pull-back adds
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
    const q = { id: p.id, name: p.name, team: p.team, log, min: avg("min") }; for (const s of ST) q[s] = avg(s); return q;
  }
  function backtest(data, opt) {
    opt = opt || {}; const N = opt.N || 2000, onProgress = opt.onProgress;
    const games = (data.recent || []).filter(g => g.total != null && g.spreadHome != null);
    const samples = [], gameRows = [], STATS = ["pts", "reb", "ast", "tpm", "pra"];
    games.forEach((g, gi) => {
      const day = ymdDash(g.day), A = g.away, H = g.home, rosters = { [A]: [], [H]: [] }, actual = {}, outs = new Set();
      for (const p of data.players) {
        const row = (p.log || []).find(x => x.d === day && (x.opp === A || x.opp === H));
        let team = row ? (row.opp === A ? H : A) : (p.team === A || p.team === H ? p.team : null);
        if (!team) continue;
        const q = asOf(p, day); if (!q || q.log.length < 3) continue;
        const recentlyPlayed = q.log.slice(0, 5).some(x => x.min > 0);
        if (!row || !(row.min > 0)) { if (recentlyPlayed && p.team === team) { outs.add(q.id); rosters[team].push(q) } continue }
        rosters[team].push(q); actual[q.id] = row;
      }
      if (rosters[A].filter(q => actual[q.id]).length < 6 || rosters[H].filter(q => actual[q.id]).length < 6) return;
      const margin = -(+g.spreadHome), total = +g.total;
      const ctx = { A, H, total, margin, exp: { [H]: (total + margin) / 2, [A]: (total - margin) / 2 } };
      const dv = t => (data.teams[t] && data.teams[t].dvp) || {};
      const S = simulate(ctx, rosters, { [A]: dv(H), [H]: dv(A) }, p => outs.has(p.id) ? { status: "Out" } : null, "bt|" + g.id, N);
      // game lines: did the home side cover, did it go over
      let cov = 0, ov = 0; for (let i = 0; i < N; i++) { if (S.score[H][i] - S.score[A][i] > margin) cov++; if (S.score[H][i] + S.score[A][i] > total) ov++ }
      const realM = g.hs - g.as, realT = g.hs + g.as;
      gameRows.push({ id: g.id, day: g.day, A, H, total, margin, as: g.as, hs: g.hs,
        pCover: cov / N, cover: realM === margin ? null : realM > margin ? 1 : 0, pOver: ov / N, over: realT === total ? null : realT > total ? 1 : 0 });
      for (const [id, row] of Object.entries(actual)) {
        const o = S.pl[id]; if (!o) continue; const q = o.q.p, L10 = q.log.filter(x => x.min > 0).slice(0, 10); if (L10.length < 5) continue;
        for (const s of STATS) {
          const v = x => s === "pra" ? x.pts + x.reb + x.ast : x[s], avg = L10.reduce((t, x) => t + v(x), 0) / L10.length;
          if (avg < (s === "tpm" ? 0.8 : s === "ast" || s === "reb" ? 1.5 : 4)) continue;   // books don't post lines this low
          const base = Math.max(0.5, Math.round(avg) - 0.5), step = Math.max(1, Math.round(avg * 0.25));
          for (const line of [base - step, base, base + step]) {
            if (line < 0.5) continue;
            const real = v(row); const h = L10.filter(x => v(x) > line).length;
            samples.push({ g: g.id, pid: id, stat: s, line, main: line === base, sim: lineProb(o, s, "over", line), l10: (h + 1) / (L10.length + 2), hit: real > line ? 1 : 0 });
          }
        }
      }
      if (onProgress) onProgress(gi + 1, games.length);
    });
    return summarize(samples, gameRows, games.length);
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
  function summarize(samples, gameRows, nGames) {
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
    const gl = k => { const rows = gameRows.filter(r => r[k] != null).map(r => ({ p: r[k === "cover" ? "pCover" : "pOver"], hit: r[k] })); return rows.length ? { n: rows.length, ...scores(rows.map(r => ({ x: r.p, hit: r.hit })), "x"), buckets: buckets(rows.map(r => ({ x: r.p, hit: r.hit })), "x") } : null };
    return {
      generated: new Date().toISOString().slice(0, 16) + "Z",
      games: gameRows.length, gamesAvailable: nGames, props: samples.length,
      days: gameRows.length ? [gameRows[0].day, gameRows[gameRows.length - 1].day] : null,
      overall: { sim: scores(samples, "sim"), cal: scores(samples, "cal"), l10: scores(samples, "l10"), coin: { brier: 0.25 } },
      buckets: { sim: buckets(samples, "sim"), cal: buckets(samples, "cal"), l10: buckets(samples, "l10") },
      byStat, confident: { "60": confident(.6), "70": confident(.7), "80": confident(.8) },
      gameLines: { cover: gl("cover"), over: gl("over") },
      calibration: cal,
    };
  }

  const api = { ST, rngOf, mkNorm, nbDraw, simulate, simArr, lineProb, hitFn, dist, isOutInj, calibrate, fitCalibration, backtest, asOf };
  root.SwishSim = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
