@echo off
setlocal
cd /d "%~dp0"
set PYTHONPATH=src
"%CD%\.venv\Scripts\python.exe" -m project_invest launch --host 127.0.0.1 --port 8000 --public
endlocal
