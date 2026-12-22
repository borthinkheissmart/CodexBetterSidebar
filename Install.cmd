@echo off
setlocal
cd /d "%~dp0"
python -I -B -X utf8 install.py
if errorlevel 1 echo See README.md for setup and manual installation.
pause
