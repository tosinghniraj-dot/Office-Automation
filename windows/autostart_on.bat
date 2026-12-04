@echo off
rem Starts Office Automation automatically when this Windows user signs in.
setlocal
set "APPDIR=%~dp0.."
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
(
  echo @echo off
  echo cd /d "%APPDIR%"
  echo start "" ".venv\Scripts\pythonw.exe" serve.py
) > "%STARTUP%\Office Automation.bat"
echo Office Automation will now start automatically when you sign in to this PC.
echo Also set Windows Power settings so this PC does not go to sleep during office hours.
pause
