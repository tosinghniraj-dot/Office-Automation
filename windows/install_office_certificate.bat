@echo off
rem Run on EACH office PC (not only the server) after HTTPS is switched on, with office-ca.crt next to this file
rem (copy it from the server PC's certs folder, or download it from the app: Connect devices).
rem Installs it for the current Windows user only; Windows asks you to confirm. Compare the fingerprint shown
rem by enable_https.bat on the server PC before you say Yes.
cd /d "%~dp0"
if exist "office-ca.crt" (set CRT=office-ca.crt) else (set CRT=..\certs\office-ca.crt)
certutil -user -addstore Root "%CRT%"
echo Done. Close and reopen the browser, then open the https:// address.
pause
