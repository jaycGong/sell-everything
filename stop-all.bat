@echo off
title 停止数字工具商店服务

echo ========================================
echo   停止数字工具商店服务
echo ========================================
echo.

REM --- 1. 停止 FRPC ---
echo [1/3] 停止 FRP 内网穿透...
tasklist /fi "imagename eq frpc.exe" 2>nul | find "frpc.exe" >nul
if not errorlevel 1 (
    taskkill /f /im frpc.exe >nul 2>&1
    timeout /t 1 /nobreak >nul
    echo   FRPC 已停止
) else (
    echo   FRPC 未运行
)

REM --- 2. 停止 Nginx ---
echo [2/3] 停止 Nginx 反向代理...
tasklist /fi "imagename eq nginx.exe" 2>nul | find "nginx.exe" >nul
if not errorlevel 1 (
    cd /d "D:\nginx-1.26.1"
    nginx.exe -s stop 2>nul
    timeout /t 2 /nobreak >nul
    tasklist /fi "imagename eq nginx.exe" 2>nul | find "nginx.exe" >nul
    if not errorlevel 1 (
        taskkill /f /im nginx.exe >nul 2>&1
    )
    echo   Nginx 已停止
) else (
    echo   Nginx 未运行
)

REM --- 3. 停止 Python Store 后端服务 ---
echo [3/3] 停止 Store 后端服务...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8000 " ^| findstr "LISTENING"') do (
    echo   停止进程 PID:%%a
    taskkill /f /pid %%a >nul 2>&1
)

timeout /t 1 /nobreak >nul
netstat -ano | findstr ":8000 " | findstr "LISTENING" >nul
if not errorlevel 1 (
    echo   Store 服务未能完全停止
) else (
    echo   Store 服务已停止
)

echo.
echo ========================================
echo   所有服务已停止
echo ========================================
echo.
pause