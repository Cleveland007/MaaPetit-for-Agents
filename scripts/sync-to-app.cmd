@echo off
setlocal
chcp 65001 >nul 2>&1
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
if exist "%ROOT%\python\python.exe" (
    set "PY=%ROOT%\python\python.exe"
) else (
    set "PY=python"
)
"%PY%" "%ROOT%\scripts\sync_to_app.py" %*
exit /b %errorlevel%
