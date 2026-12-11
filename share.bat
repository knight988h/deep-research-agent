@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem 共享模式：手机/同事在同一个 WiFi 下就能打开
set "HOST=0.0.0.0"
set "RATE_LIMIT=6"

set "PY="
where python >nul 2>nul
if %errorlevel%==0 set "PY=python"
if not defined PY (
    where py >nul 2>nul
    if %errorlevel%==0 set "PY=py"
)
if not defined PY if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\python\python.exe" set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-next-primary-runtime\dependencies\python\python.exe"
if not defined PY (
    echo [x] Python not found.
    pause
    exit /b 1
)

echo.
echo ================================================
echo  共享模式：手机和电脑连同一个 WiFi
echo  下面会打印带访问码的链接，直接用手机扫/输入
echo ================================================
echo.

"%PY%" web.py

pause
