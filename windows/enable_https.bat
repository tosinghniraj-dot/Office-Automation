@echo off
rem Switches on HTTPS for the office network (needed before the Credential vault shows passwords on other PCs).
rem Makes the office certificate in the certs folder; run again if this PC's IP address changes.
cd /d "%~dp0.."
".venv\Scripts\python.exe" serve.py --https
echo.
echo Now run restart.bat. Then install certs\office-ca.crt on each office PC (install_office_certificate.bat).
pause
