@echo off
title Sadguru Chapati Center - Standalone Website
cd /d "%~dp0"
echo Starting Sadguru Chapati Center Website on http://127.0.0.1:5050 ...
echo Admin Panel: http://127.0.0.1:5050/admin/login
".venv\Scripts\python.exe" app.py
pause
