@echo off
setlocal EnableExtensions EnableDelayedExpansion
title Digital Empire - 一键启动
cd /d "%~dp0"

echo ========================================
echo   Digital Empire 一键启动
echo   目录: %~dp0
echo ========================================
echo.

REM --- 路径配置（PROJECT_DIR 自动取脚本所在目录）---
set "PROJECT_DIR=%~dp0"
if "%PROJECT_DIR:~-1%"=="\" set "PROJECT_DIR=%PROJECT_DIR:~0,-1%"
set "NGINX_DIR=D:\nginx-1.26.1"
set "FRPC_DIR=D:\tool\frp_0.68.0_windows_amd64"
set "LOG_DIR=%PROJECT_DIR%\logs"
set "PG_CONTAINER=sell-everything-pg"
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

REM docker 命令（PATH 里没有就用 Docker Desktop 自带的）
set "DOCKER=docker"
docker version >nul 2>&1
if errorlevel 1 if exist "%ProgramFiles%\Docker\Docker\resources\bin\docker.exe" set "DOCKER=%ProgramFiles%\Docker\Docker\resources\bin\docker.exe"

REM ============================================================
REM  1/4 确保 PostgreSQL 数据库就绪（Docker 容器，端口 5433）
REM ============================================================
echo [1/4] 检查 PostgreSQL 数据库（端口 5433）...
netstat -ano | findstr ":5433 " | findstr "LISTENING" >nul
if not errorlevel 1 (
    echo        数据库端口 5433 已在监听
    goto :DB_DONE
)

echo        5433 未监听，检查 Docker...
"%DOCKER%" info >nul 2>&1
if errorlevel 1 (
    if exist "%ProgramFiles%\Docker\Docker\Docker Desktop.exe" (
        echo        正在启动 Docker Desktop（首次启动可能需要 1-3 分钟）...
        start "" "%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
    ) else (
        echo [错误] 未检测到 Docker，且 5433 端口没有数据库服务。
        echo        请先启动 Docker Desktop，或手动启动 PostgreSQL。
        goto :FAIL
    )
)

echo        等待 Docker 引擎就绪...
call :WAITDOCKER 180
if errorlevel 1 (
    echo [错误] Docker 引擎在 180 秒内未就绪，请打开 Docker Desktop 检查状态。
    goto :FAIL
)

"%DOCKER%" inspect "%PG_CONTAINER%" >nul 2>&1
if errorlevel 1 (
    echo [错误] Docker 中不存在数据库容器 "%PG_CONTAINER%"。
    echo        请确认容器名称，或修改本脚本顶部的 PG_CONTAINER 变量。
    goto :FAIL
)

echo        启动数据库容器 %PG_CONTAINER% ...
"%DOCKER%" start "%PG_CONTAINER%" >nul 2>&1
call :WAITPORT 5433 60
if errorlevel 1 (
    echo [错误] 数据库容器已启动，但 60 秒内 5433 端口仍不可用。
    echo        可运行 "%DOCKER%" logs %PG_CONTAINER% 查看原因。
    goto :FAIL
)
call :SLEEP 3
echo        数据库就绪
:DB_DONE
echo.

REM ============================================================
REM  2/4 检测可用 Python（必须真正装有项目依赖才算通过）
REM ============================================================
echo [2/4] 检测 Python 运行环境...
set "PYTHON="

if exist "%PROJECT_DIR%\.venv\Scripts\python.exe" call :CHECKPY "%PROJECT_DIR%\.venv\Scripts\python.exe"
if exist "%PROJECT_DIR%\venv\Scripts\python.exe"  call :CHECKPY "%PROJECT_DIR%\venv\Scripts\python.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" call :CHECKPY "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" call :CHECKPY "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" call :CHECKPY "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if exist "%USERPROFILE%\miniconda3\python.exe" call :CHECKPY "%USERPROFILE%\miniconda3\python.exe"
if exist "C:\Python312\python.exe" call :CHECKPY "C:\Python312\python.exe"

if not defined PYTHON (
    for /f "delims=" %%i in ('where python 2^^^>nul') do (
        echo %%i | findstr /i "WindowsApps" >nul || call :CHECKPY "%%i"
    )
)

if not defined PYTHON (
    echo.
    echo [错误] 未找到可用的 Python，或现有 Python 缺少项目依赖。
    echo        需要 Python 3.11+ 并安装以下依赖:
    echo          fastapi uvicorn sqlalchemy asyncpg scikit-learn apscheduler pydantic-settings
    echo        安装命令:
    echo          python -m pip install fastapi uvicorn sqlalchemy asyncpg scikit-learn apscheduler pydantic-settings
    goto :FAIL
)
echo        使用: !PYTHON!
echo.

REM ============================================================
REM  3/4 启动 Store 后端服务（独立窗口，崩溃后窗口保留可见）
REM ============================================================
echo [3/4] 启动 Store 后端服务（端口 8000）...
netstat -ano | findstr ":8000 " | findstr "LISTENING" >nul
if not errorlevel 1 (
    echo        端口 8000 已有服务在运行，跳过
) else (
    start "Digital Empire Store (8000)" /D "%PROJECT_DIR%" cmd /k ""!PYTHON!" -m empire.server"
    echo        正在等待服务就绪（最多 40 秒）...
    call :WAITPORT 8000 40
    if errorlevel 1 (
        echo.
        echo [失败] Store 服务在 40 秒内未能监听 8000 端口。
        echo        请看刚弹出的 "Digital Empire Store (8000)" 窗口里的报错，
        echo        或查看日志目录: %LOG_DIR%
        goto :FAIL
    )
    echo        Store 服务启动成功
)
echo.

REM ============================================================
REM  4/4 启动 Nginx 与 FRPC（可选，失败不影响 Store）
REM ============================================================
echo [4/4] 启动 Nginx 与 FRP 内网穿透...
tasklist /fi "imagename eq nginx.exe" 2>nul | find /i "nginx.exe" >nul
if not errorlevel 1 (
    echo        Nginx 已在运行
) else (
    if exist "%NGINX_DIR%\nginx.exe" (
        start "" /D "%NGINX_DIR%" /B nginx.exe
        call :SLEEP 2
        tasklist /fi "imagename eq nginx.exe" 2>nul | find /i "nginx.exe" >nul
        if not errorlevel 1 (echo        Nginx 启动成功（端口 80）) else (echo [提示] Nginx 启动命令已执行，但未检测到进程，请手动检查)
    ) else (
        echo [提示] 未找到 Nginx（%NGINX_DIR%），跳过
    )
)
tasklist /fi "imagename eq frpc.exe" 2>nul | find /i "frpc.exe" >nul
if not errorlevel 1 (
    echo        FRPC 已在运行
) else (
    if exist "%FRPC_DIR%\frpc.toml" (
        start "FRPC Client" /D "%FRPC_DIR%" /B frpc.exe -c frpc.toml
        call :SLEEP 3
        tasklist /fi "imagename eq frpc.exe" 2>nul | find /i "frpc.exe" >nul
        if not errorlevel 1 (echo        FRPC 启动成功) else (echo [提示] FRPC 启动命令已执行，但未检测到进程，请手动检查)
    ) else (
        echo [提示] 未找到 FRPC 配置（%FRPC_DIR%\frpc.toml），跳过
    )
)

echo.
echo ========================================
echo   全部启动完成！
echo ========================================
echo.
echo   商城首页 : http://localhost/
echo   直连入口 : http://localhost:8000/
echo   商品页面 : http://localhost/products
echo   研报工厂 : http://localhost:8000/reports
echo   接口文档 : http://localhost:8000/api/docs
echo.
echo   停止服务请运行: stop-all.bat
echo.
pause
exit /b 0

REM ============================================================
REM  子程序
REM ============================================================

REM 检查某个 python.exe 是否能导入项目核心依赖
:CHECKPY
if defined PYTHON goto :eof
"%~1" -c "import fastapi,uvicorn,sqlalchemy,asyncpg,sklearn,apscheduler" >nul 2>&1
if not errorlevel 1 set "PYTHON=%~1"
goto :eof

REM 等待端口进入 LISTENING 状态: WAITPORT 端口号 最大等待秒数
:WAITPORT
set "_WP_PORT=%~1"
set "_WP_MAX=%~2"
set "_WP_N=0"
:WP_LOOP
netstat -ano | findstr ":%_WP_PORT% " | findstr "LISTENING" >nul
if not errorlevel 1 exit /b 0
set /a _WP_N+=1
if %_WP_N% geq %_WP_MAX% exit /b 1
call :SLEEP 1
goto :WP_LOOP

REM 等待 Docker 引擎就绪: WAITDOCKER 最大等待秒数
:WAITDOCKER
set "_WD_MAX=%~1"
set "_WD_N=0"
:WD_LOOP
"%DOCKER%" info >nul 2>&1
if not errorlevel 1 exit /b 0
set /a _WD_N+=6
if %_WD_N% geq %_WD_MAX% exit /b 1
call :SLEEP 6
goto :WD_LOOP

REM 兼容重定向输入场景的等待（秒）: SLEEP 秒数
:SLEEP
set /a _SL_N=%~1+1
ping -n %_SL_N% 127.0.0.1 >nul
goto :eof

:FAIL
echo.
echo ========================================
echo   启动未完成，请根据上面的提示处理
echo ========================================
echo.
pause
exit /b 1
