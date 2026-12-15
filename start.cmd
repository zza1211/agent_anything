@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>&1
if errorlevel 1 (
    py -3 -B -X utf8 run.py
) else (
    python -B -X utf8 run.py
)
if errorlevel 1 pause
