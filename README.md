# SWISH list

NBA slate, odds comparison and parlay builder. Pulls tonight's games, stats, injuries and odds from:

| Source | What it provides |
|---|---|
| ESPN | Games, standings, injuries, player stats and game logs, DraftKings game lines |
| FanDuel | Moneyline, spread, total, player props |
| Polymarket | Moneyline, alt spreads and totals, player props (ask price) |
| Kalshi | Moneyline, alt spreads and totals, player props (ask price, before fees) |

Hard Rock Bet and DraftKings' own site block automated requests, so they aren't included.

## Simulation engine

The site plays each upcoming game 5,000 times in your browser (the `simulation engine` block in `site/index.html`):

- Team scoring is anchored to the books' total and spread (team averages when no lines are posted).
- Player minutes come from recent games. Minutes of players ruled out go to their teammates, and blowouts bench starters.
- Per-minute production blends the last 20 games with the season. Last season's averages count as 10 extra games, so they matter most early on and fade as games pile up (`prev` in `data.json`). The opponent's defense against each stat (`dvp` in `data.json`, built by `build_data.py`) adjusts rebounds, assists, threes, steals and blocks.
- Pace, team shooting nights and shot sharing between teammates are drawn once per simulated game. Legs from the same game therefore move together, and a parlay's chance is counted in the same simulated games instead of multiplying each leg's chance.

It powers the **Sim** chances on player pages, game pages and parlays, the projected box scores, and the quick-pick rankings. The engine lives in `site/sim.js`.

For moneyline, spread and total bets, the site shows the books' own chance with their margin removed. The sim only adds how same-game legs move together, because the model check found the sim's leans against the closing spread didn't hold up.

### Model check

Every update, `scripts/backtest.js` (Node, run by the workflow) replays this season's finished games (up to 60 days back):

- Each game is replayed with only the game logs from before that day, starting from DraftKings' closing total and spread (`recent` in `data.json`).
- It replays the way the site sees a game live: a player counts as ruled out only if he also missed his team's previous game. Marking everyone who sat as ruled out (hindsight) hid a lean toward unders, because live, surprise absences can't be known.
- It scores each player line against what actually happened, against the last-10 hit rate, and against the books' real closing lines once the archive has them. It also checks projected minutes against minutes played.
- It writes `site/backtest.json`. That file holds the results shown at `#model`, a small per-stat correction, and, once 500 real closing lines are saved, a sim + books blend. The site applies both to every simulated chance.

A shot-zone matchup (where each defense gives up points: rim, short, mid-range, three, free throws, from ESPN's play-by-play) is built in but switched off. It didn't beat the model without it. The zones keep accumulating in the archive, so it can be retested later in the season: run `build_data.py` with `SHOT_ZONES=1`, then backtest with `zone`/`zone3` set.

The sim's settings (`PARAMS` in `site/sim.js`) were tuned against the season with `SwishSim.tune()`. No Node on your PC? Open the Model check page and press **Run it in this browser**.

### Archive

`scripts/archive.py` saves, for every game:

- the sportsbooks' closing prop lines
- the pregame injury report

Each run snapshots games that haven't started into `site/archive_live.json`, which is published so the next run can pick it up. When a game tips off, its last snapshot is written to `props/YYYYMMDD.json` and `injuries/YYYYMMDD.json`. The workflow commits these to a separate `archive` branch, along with `games.json` (every finished game's closing lines and starters). The branch only changes when games tip off, and main never gets these commits.

## Project layout

```
site/index.html                     the whole website (one file)
site/data.json                      generated data the page loads
scripts/build_data.py               step 1: ESPN games, stats, injuries, DK lines
scripts/build_odds.py               step 2: FanDuel, Polymarket, Kalshi prices
scripts/archive.py                  step 3: saves closing prop lines + injury reports (archive branch)
scripts/backtest.js                 step 4: model check, writes site/backtest.json
site/sim.js                         the simulation engine (site + model check)
.github/workflows/update-odds.yml   rebuilds and republishes every 10 minutes
run_local.bat                       run it on your own PC with live updates
```

No packages to install: the scripts only use the Python standard library.

## Run it on your PC

Double-click `run_local.bat`. It opens http://localhost:8000 and refreshes the odds every 5 minutes. The page itself checks for new data every 2 minutes.

Or by hand:

```
python scripts/build_data.py site/data.json
python scripts/build_odds.py site/data.json
python -m http.server 8000 -d site
```

## Install as an app

The site is a progressive web app. Open it on your phone and:

- **iPhone (Safari):** tap Share, then **Add to Home Screen**.
- **Android (Chrome):** tap **Install app** in the top bar, or menu → **Install app**.

Installed, it opens full screen with a bottom tab bar, pull-to-refresh, swipe-from-the-left-edge to go back, and the last odds stay available offline. App icons are drawn by `scripts/make_icons.py`.

## Automatic updates

The GitHub Actions workflow rebuilds the data and republishes the site every 10 minutes from about 9am to 2am Eastern.

- GitHub can delay scheduled runs by several minutes when it's busy, and pauses schedules on repos with no activity for 60 days. Push any commit or press **Run workflow** to wake it up.
- The FanDuel, Polymarket and Kalshi feeds are unofficial public endpoints. If one changes or blocks GitHub's servers, that source drops out and the rest keep working. Check the run log on the Actions tab to see which.
- To change how often it runs, edit the `cron` lines in `.github/workflows/update-odds.yml`.
