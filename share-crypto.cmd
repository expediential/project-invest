@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%CD%\src"
if exist "%ProgramFiles(x86)%\cloudflared\cloudflared.exe" set "PATH=%ProgramFiles(x86)%\cloudflared;%PATH%"
"%CD%\.venv\Scripts\python.exe" -m project_invest share-crypto %*
exit /b %ERRORLEVEL%
