@echo off
rem Start Gulaman Orders in the background (no window). Log: %APPDATA%\gulaman\gulaman.log
cd /d "%~dp0.."
start "" ".venv\Scripts\pythonw.exe" serve.py
