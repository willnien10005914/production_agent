@echo off
REM Run from the folder that CONTAINS the "collector" directory:  collector\run_collector.bat
REM Requires Python 3.8+ (standard library only, nothing to pip install).
cd /d "%~dp0\.."
python -m collector.windows_collector.collector --config collector\collector_config.json
pause
