// Model check: replays the last two weeks of finished games with the site's simulation engine (site/sim.js),
// scores it against what actually happened, and fits the calibration the site applies to simulated chances.
// Usage: node scripts/backtest.js site/data.json site/backtest.json
const fs = require("fs"), path = require("path");
const sim = require(path.join(__dirname, "..", "site", "sim.js"));
const [inp = "site/data.json", out = "site/backtest.json"] = process.argv.slice(2);
const data = JSON.parse(fs.readFileSync(inp, "utf8"));
const t0 = Date.now();
const res = sim.backtest(data, { N: +process.env.BACKTEST_N || 2000 });
fs.writeFileSync(out, JSON.stringify(res));
const o = res.overall || {};
console.log(`${res.games} of ${res.gamesAvailable} games, ${res.props} prop lines in ${((Date.now() - t0) / 1000).toFixed(1)}s`);
if (o.sim) console.log("Brier (lower is better): sim", o.sim.brier, "calibrated", o.cal.brier, "last-10 hit rate", o.l10.brier, "coin flip 0.25");
console.log("calibration", JSON.stringify(res.calibration));
