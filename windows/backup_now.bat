@echo off
rem Writes a backup copy of the database to the backups folder now (one is also made automatically every day).
cd /d "%~dp0.."
".venv\Scripts\python.exe" serve.py --backup
echo Copy the backups folder to a pen drive or cloud folder regularly.
pause
