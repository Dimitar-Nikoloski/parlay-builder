// Model check: replays this season's finished games with the site's simulation engine (site/sim.js),
// scores it against what actually happened (and against the books' real closing lines once the archive has them),
// and fits the correction and sim/books blend the site applies.
// Usage: node scripts/backtest.js site/data.json site/backtest.json archive
const fs = require("fs"), path = require("path");
const sim = require(path.join(__dirname, "..", "site", "sim.js"));
const [inp = "site/data.json", out = "site/backtest.json", arc = "archive"] = process.argv.slice(2);
const data = JSON.parse(fs.readFileSync(inp, "utf8"));
// archive/props/YYYYMMDD.json and archive/injuries/YYYYMMDD.json -> { day: { gameId: {...} } }
function loadDir(kind) {
  const dir = path.join(arc, kind), outp = {};
  if (!fs.existsSync(dir)) return outp;
  for (const f of fs.readdirSync(dir)) if (/^\d{8}\.json$/.test(f)) {
    try { outp[f.slice(0, 8)] = JSON.parse(fs.readFileSync(path.join(dir, f), "utf8")) } catch (e) { console.log("skipping", f, e.message) }
  }
  return outp;
}
const propHist = loadDir("props"), injHist = loadDir("injuries");
const t0 = Date.now();
const res = sim.backtest(data, { N: +process.env.BACKTEST_N || 1500, propHist, injHist });
fs.writeFileSync(out, JSON.stringify(res));
const o = res.overall || {};
console.log(`${res.games} of ${res.gamesAvailable} games, ${res.props} prop lines in ${((Date.now() - t0) / 1000).toFixed(1)}s`);
console.log(`archive: ${Object.keys(propHist).length} days of closing lines, ${Object.keys(injHist).length} days of injury reports; ${res.injuryReports} games used a saved report`);
if (o.sim) console.log("Brier (lower is better): sim", o.sim.brier, "corrected", o.cal.brier, "last-10 hit rate", o.l10.brier, "coin flip 0.25");
if (res.real) console.log("real closing lines:", res.real.n, "sim", res.real.cal.brier, "books", res.real.mkt.brier, "blend", res.real.blend && res.real.blend.brier);
if (res.minutes) console.log("minutes: average miss", res.minutes.all.mae);
