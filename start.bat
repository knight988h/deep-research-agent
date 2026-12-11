@echo off
rem ---------------------------------------------------------------
rem  Deep Research Agent launcher
rem  NOTE: keep this file ASCII-only. cmd.exe parses .bat with the
rem  OEM codepage (936/GBK on zh-CN), so UTF-8 Chinese comments
rem  break command parsing. Chinese output comes from Python.
rem ---------------------------------------------------------------
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PY="
rem Do NOT rely on `where python`: the Microsoft Store python is an app
rem execution alias. `where` finds it, but running it returns 9009 and does
rem nothing. Only treat it as usable if it can actually execute code.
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
echo.

if "%~1"=="" (
    "%PY%" run.py --demo
) else (
    "%PY%" run.py %*
)

echo.
pause
