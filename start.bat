@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")

if not exist .venv (
  echo Creating virtual environment...
  %PY% -m venv .venv
)
call .venv\Scripts\activate.bat

echo Installing dependencies...
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -e ".[pdf]"

if not exist .env (
  copy .env.example .env >nul
  for /f "delims=" %%p in ('python -c "import secrets;print(secrets.token_urlsafe(9))"') do set "PW=%%p"
  powershell -NoProfile -Command "(Get-Content .env) -replace '^WEB_PASSWORD=.*','WEB_PASSWORD=%PW%' | Set-Content .env"
  echo Created .env - dashboard password: %PW%
)

findstr /R /C:"^IMAP_USER=." .env >nul
if errorlevel 1 (
  echo.
  echo Gmail setup: use an App Password ^(Google Account ^> Security ^> App passwords^).
  echo It is 16 characters; your normal Gmail password will not work.
  echo Press Enter at the address prompt if you only use SMS/app OTP.
  set /p EMAIL=Gmail address: 
  if defined EMAIL (
    set /p APPPW=Gmail app password: 
    set "EMAIL=%EMAIL: =%"
    set "APPPW=%APPPW: =%"
    powershell -NoProfile -Command "$c=Get-Content .env; $c=$c -replace '^IMAP_HOST=.*','IMAP_HOST=imap.gmail.com'; $c=$c -replace '^IMAP_USER=.*','IMAP_USER=%EMAIL%'; $c=$c -replace '^IMAP_PASSWORD=.*','IMAP_PASSWORD=%APPPW%'; Set-Content .env $c"
    echo Saved Gmail settings to .env
  ) else (
    echo SMS-only mode: forward codes to the Ingest URL shown in Settings.
  )
)

start "" http://localhost:8080
echo.
echo Starting OTP Relay at http://localhost:8080 - close this window to stop.
python -m otpbot --web
echo Bot stopped.
pause
