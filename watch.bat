@echo off
cd /d "%~dp0"
echo === agent-bus: start a live run ===
echo.
set /p GOAL=Goal:
set /p STOP=Done when:
if exist config.json (set CFG=--config config.json) else (set CFG=)
start "agent-bus run" cmd /k py orchestrate.py %CFG% --db agent_bus.db --goal "%GOAL%" --stop "%STOP%"
start "agent-bus UI" cmd /k py web.py --db agent_bus.db --port 8000 --no-open
timeout /t 2 /nobreak >nul
start "" http://localhost:8000/latest
