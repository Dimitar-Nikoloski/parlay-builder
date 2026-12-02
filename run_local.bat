@echo off
REM Pulls fresh odds every 5 minutes and serves the site at http://localhost:8000
cd /d "%~dp0"
REM SportsGameOdds key lives in sgo_key.txt next to this file (git ignores it)
if exist sgo_key.txt set /p SGO_API_KEY=<sgo_key.txt
start "SWISH list server" python -m http.server 8000 -d site
start "" http://localhost:8000
:loop
echo [%time%] Updating data...
python scripts\build_data.py site\data.json && python scripts\build_odds.py site\data.json
echo Next update in 5 minutes. Close this window to stop updating.
timeout /t 300 /nobreak >nul
goto loop
