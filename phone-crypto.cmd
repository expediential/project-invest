@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%CD%\src"
"%CD%\.venv\Scripts\python.exe" -m project_invest share-crypto --lan %*
exit /b %ERRORLEVEL%
