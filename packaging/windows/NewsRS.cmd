@echo off
setlocal
chcp 65001 >nul
"%~dp0runtime\python.exe" -I -X utf8 -u "%~dp0launch.py"
if errorlevel 1 (
  echo.
  echo NewsRS se nepodarilo spustit. Zkontrolujte zpravu vyse.
  pause
)
