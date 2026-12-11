@echo off
rem 放行 8765 端口给局域网访问。需要管理员权限，脚本会自己弹 UAC。
chcp 65001 >nul

net session >nul 2>&1
if %errorlevel% neq 0 (
    echo 需要管理员权限，正在弹出授权窗口...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

echo 正在放行 TCP 8765 ...
netsh advfirewall firewall delete rule name="Research Agent 8765" >nul 2>&1
netsh advfirewall firewall add rule name="Research Agent 8765" dir=in action=allow protocol=TCP localport=8765 profile=private,domain
if %errorlevel%==0 (
    echo.
    echo [OK] 已放行 8765（仅专用网络和域网络）
    echo      公网/公用网络不放行，避免在咖啡厅等场合暴露。
) else (
    echo [x] 放行失败，请确认是管理员权限。
)
echo.
pause
