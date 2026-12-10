@echo off
setlocal
cd /d "%~dp0"
python diagnose_mgba_gdb.py
echo.
pause
