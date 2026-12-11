@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem 双击这个文件：自动起服务 + 公网隧道，链接自动复制到剪贴板
rem 关闭窗口即停止（服务和隧道一起退出）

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
echo ============================================================
echo   手机访问模式
echo   1) 自动启动服务
echo   2) 自动建立公网隧道
echo   3) 链接自动复制到剪贴板
echo   关闭本窗口即全部停止
echo ============================================================
echo.

"%PY%" launch.py

echo.
echo 已停止。按任意键关闭。
pause >nul
