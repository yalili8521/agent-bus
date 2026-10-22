@echo off
cd /d "%~dp0"
echo === agent-bus: history viewer ===
echo Opening http://localhost:8000  (Ctrl+C in this window to stop)
py web.py --db agent_bus.db --port 8000
