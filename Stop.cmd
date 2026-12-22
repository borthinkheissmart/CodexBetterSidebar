@echo off
cd /d "%~dp0"
python -B server.py --stop
if errorlevel 1 pause
