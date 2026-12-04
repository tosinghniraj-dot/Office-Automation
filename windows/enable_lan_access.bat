@echo off
rem Allows other PCs and phones on the OFFICE network to open the app (Windows Firewall rule).
rem Needs administrator rights; Windows will ask for permission.
setlocal
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
cd /d "%~dp0.."
set PORT=8000
if exist config.env for /f "usebackq tokens=1,2 delims==" %%a in ("config.env") do if /i "%%a"=="OFFICE_PORT" set PORT=%%b
netsh advfirewall firewall delete rule name="Office Automation" >nul 2>&1
netsh advfirewall firewall add rule name="Office Automation" dir=in action=allow protocol=TCP localport=%PORT% profile=private,domain
if errorlevel 1 ( echo Could not add the firewall rule. & pause & exit /b 1 )
echo Done. Port %PORT% is open on PRIVATE and DOMAIN networks only (not on public Wi-Fi).
echo Make sure the office network is set as "Private" in Windows network settings.
pause
