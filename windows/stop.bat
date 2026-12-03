@echo off
rem Stops Office Automation.
cd /d "%~dp0.."
".venv\Scripts\python.exe" serve.py --stop
timeout /t 2 /nobreak >nul
