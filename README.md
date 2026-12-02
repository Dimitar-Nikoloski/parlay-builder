# SWISH list

NBA slate, odds comparison and parlay builder. Pulls tonight's games, stats, injuries and odds from:

| Source | What it provides |
|---|---|
| ESPN | Games, standings, injuries, player stats and game logs, DraftKings game lines |
| FanDuel | Moneyline, spread, total, player props |
| Polymarket | Moneyline, alt spreads and totals, player props (ask price) |
| Kalshi | Moneyline, alt spreads and totals, player props (ask price, before fees) |

Hard Rock Bet and DraftKings' own site block automated requests, so they aren't included.

## Project layout

```
site/index.html                     the whole website (one file)
site/data.json                      generated data the page loads
scripts/build_data.py               step 1: ESPN games, stats, injuries, DK lines
scripts/build_odds.py               step 2: FanDuel, Polymarket, Kalshi prices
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
