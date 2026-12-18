@echo off
setlocal
rem One-time setup for Gulaman Orders on Windows. Safe to run again (e.g. after an update).
cd /d "%~dp0.."
echo.
echo === Gulaman Orders setup ===
echo App folder: %CD%
echo.

where py >nul 2>nul
if errorlevel 1 (
  echo [!] Python is not installed. Install it from https://www.python.org/downloads/
  echo     then run this file again.
  goto :fail
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/5] Creating Python environment...
  py -3 -m venv .venv || goto :fail
) else (
  echo [1/5] Python environment already exists.
)

echo [2/5] Installing app packages...
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt || goto :fail

if not exist "%APPDATA%\gulaman\config.env" (
  echo [3/5] Choose the passwords.
  ".venv\Scripts\python.exe" serve.py --setup || goto :fail
) else (
  echo [3/5] Passwords already set. To change them: .venv\Scripts\python.exe serve.py --setup
)

echo [4/5] Start automatically at login, and never sleep while plugged in...
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
> "%STARTUP%\Gulaman Orders.bat" echo @call "%CD%\windows\start-gulaman.bat"
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
call "%CD%\windows\stop-gulaman.bat" >nul 2>nul
call "%CD%\windows\start-gulaman.bat"

echo [5/5] Private HTTPS address through Tailscale...
set "TS=tailscale"
where tailscale >nul 2>nul || set "TS=%ProgramFiles%\Tailscale\tailscale.exe"
"%TS%" version >nul 2>nul
if errorlevel 1 (
  echo [!] Tailscale not found. Install it from https://tailscale.com/download, sign in,
  echo     then run this file again.
  goto :fail
)
"%TS%" serve --bg 5000 || (
  echo [!] tailscale serve failed. Is HTTPS turned on for your tailnet? See the guide, step 2.
  goto :fail
)
echo.
echo === Done. Open this address on your phone (Tailscale app turned on): ===
"%TS%" serve status
echo.
pause
exit /b 0

:fail
echo.
echo Setup stopped. Take a photo of this window and send it to your brother.
pause
exit /b 1
