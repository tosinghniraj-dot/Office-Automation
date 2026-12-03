@echo off
rem Office Automation - first-time installation on the office server PC.
rem Needs Python 3.12 or newer from python.org ("Add python.exe to PATH" ticked) and internet once.
setlocal
cd /d "%~dp0.."
echo ============================================================
echo  Office Automation - installation
echo ============================================================
where py >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Install Python 3.12 or newer from https://www.python.org/downloads/
  echo During installation tick "Add python.exe to PATH". Then run this file again.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Creating the program folder .venv ...
  py -3 -m venv .venv
  if errorlevel 1 ( echo Could not create .venv & pause & exit /b 1 )
)
echo Installing the required packages ...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 ( echo Package installation failed. Check the internet connection and run again. & pause & exit /b 1 )
".venv\Scripts\python.exe" serve.py --setup
if errorlevel 1 ( pause & exit /b 1 )
echo.
set /p HAS_PARTNER="Create the Partner login now? (Y/N): "
if /i "%HAS_PARTNER%"=="Y" (
  set /p PUSER="Partner username (e.g. niraj): "
  call ".venv\Scripts\python.exe" manage.py create_partner %%PUSER%%
)
echo.
echo Installation complete.
echo  - start.bat              starts the app (and opens it in the browser)
echo  - enable_lan_access.bat  once, so other PCs and phones can connect
echo  - autostart_on.bat       start the app automatically when this PC starts
pause
