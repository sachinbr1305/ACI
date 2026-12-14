@echo off
cd /d "%~dp0"
if "%~1"=="cli" (
    python run_app.py --cli
) else (
    python run_app.py
)
