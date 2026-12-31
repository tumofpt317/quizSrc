@echo off
chcp 65001 >nul
title FU Quiz Tool - Terminal Server
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -u main.py bridge
) else (
    python -u main.py bridge
)

pause
