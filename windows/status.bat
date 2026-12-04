@echo off
rem Shows whether Office Automation is running and the addresses other devices can open.
cd /d "%~dp0.."
".venv\Scripts\python.exe" serve.py --status
pause
