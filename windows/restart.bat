@echo off
rem Restarts Office Automation (use after an update).
cd /d "%~dp0.."
".venv\Scripts\python.exe" serve.py --stop
timeout /t 2 /nobreak >nul
call "%~dp0start.bat"
