@echo off
rem Stops Office Automation from starting automatically.
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
if exist "%STARTUP%\Office Automation.bat" del "%STARTUP%\Office Automation.bat"
echo Automatic start switched off.
pause
