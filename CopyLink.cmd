@echo off
cd /d "%~dp0"
if not exist .access (
  echo Run Start.cmd first.
  pause
  exit /b 1
)
powershell.exe -NoProfile -Command "$key=(Get-Content -Raw -LiteralPath '.access').Trim(); Set-Clipboard -Value ('http://127.0.0.1:47831/#'+$key)"
if errorlevel 1 pause
