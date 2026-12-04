@echo off
rem Starts Office Automation in the background and opens it in the browser.
setlocal
cd /d "%~dp0.."
if not exist ".venv\Scripts\pythonw.exe" ( echo Run install.bat first. & pause & exit /b 1 )
set PORT=8000
if exist config.env for /f "usebackq tokens=1,2 delims==" %%a in ("config.env") do if /i "%%a"=="OFFICE_PORT" set PORT=%%b
start "" ".venv\Scripts\pythonw.exe" serve.py
echo Starting Office Automation on port %PORT% ...
timeout /t 4 /nobreak >nul
start "" "http://localhost:%PORT%/"
