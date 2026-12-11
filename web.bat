@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem ---------------------------------------------------------------
rem  Launch the web UI and open the browser.
rem  Keep this file ASCII-only: cmd parses .bat with the OEM codepage,
rem  so UTF-8 Chinese comments would break command parsing.
rem ---------------------------------------------------------------

set "PY="
rem Probe with `python -c`: the Store alias passes `where` but executes nothing.
python -c "import sys" >nul 2>nul
if %errorlevel%==0 set "PY=python"
if not defined PY (
    py -c "import sys" >nul 2>nul
    if %errorlevel%==0 set "PY=py"
)
if not defined PY if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\python\python.exe" set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\python\python.exe"

if not defined PY (
    echo.
    echo [x] Python not found.
    echo     Install Python 3.10+ and check "Add python.exe to PATH":
    echo     https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

echo [i] interpreter: %PY%
echo [i] starting web server on http://127.0.0.1:8765
echo [i] browser opens automatically. Close this window to stop.
echo.

rem Browser opening is handled by web.py itself (webbrowser.open),
rem not by a nested `start` command - quoting inside .bat is too fragile.
"%PY%" web.py

echo.
echo Server stopped. Press any key to close.
pause >nul
