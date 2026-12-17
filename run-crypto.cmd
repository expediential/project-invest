@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%CD%\src"
"%CD%\.venv\Scripts\python.exe" -m project_invest launch --profile crypto --terminal --auto-update %*
set "PROJECT_INVEST_EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %PROJECT_INVEST_EXIT_CODE%
