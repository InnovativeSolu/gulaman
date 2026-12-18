@echo off
rem Stop Gulaman Orders (only the app's own process, using its PID file).
set "PIDFILE=%APPDATA%\gulaman\gulaman.pid"
if not exist "%PIDFILE%" (
  echo Gulaman Orders is not running.
  exit /b 0
)
set /p PID=<"%PIDFILE%"
rem Filter on the image name too, so a reused PID can never kill another program.
taskkill /f /fi "PID eq %PID%" /fi "IMAGENAME eq pythonw.exe" | find "SUCCESS" >nul && echo Stopped. || echo It was not running.
del "%PIDFILE%" >nul 2>nul
