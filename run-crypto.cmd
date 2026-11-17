@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%CD%\src"
"%CD%\.venv\Scripts\python.exe" -m project_invest launch --profile crypto %*
endlocal
