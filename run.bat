@echo off
setlocal
cd /d "%~dp0"
title ARAMHelper - 关掉这个窗口就退出

set "PY=%~dp0.venv\Scripts\python.exe"
set "ERR=%~dp0run_error.log"

if not exist "%PY%" goto novenv

rem 用绝对路径调 tasklist/find：机器上装了 Git、MSYS 时，PATH 里的 find.exe
rem 是 GNU 的，参数 /i 会被它当成路径，检查就直接失效。
"%SystemRoot%\System32\tasklist.exe" /fi "imagename eq ARAMHelper.exe" 2>nul | "%SystemRoot%\System32\find.exe" /i "ARAMHelper.exe" >nul
if not errorlevel 1 (
    echo [!] 检测到 ARAMHelper.exe 已经在运行
    echo     先用控制条最右的【退出】关掉它，再跑这个脚本
    echo.
)

if exist "%ERR%" del /q "%ERR%"
echo 启动中，屏幕上方会出现控制条。这个窗口留着看日志，关掉它程序就退出。
echo.

rem stderr 单独存一份：窗口一关，报错就再也找不回来了
"%PY%" -m app.main --min-console %* 2>"%ERR%"
set "RC=%ERRORLEVEL%"
echo.

if not exist "%ERR%" goto done
for %%F in ("%ERR%") do set "ESZ=%%~zF"
if "%ESZ%"=="0" goto done
echo ---------- 错误输出 ----------
type "%ERR%"
echo ------------------------------

:done
if "%RC%"=="0" (
    echo 程序已退出。
) else (
    echo 程序退出，代码 %RC%
)
if "%RC%"=="3" echo 原因：已经有一个实例在运行，见上面的提示。
echo 运行日志在 data\run.log，排错时把它和 run_error.log 一起发过来。
echo.
pause
exit /b %RC%

:novenv
echo [x] 找不到虚拟环境：%PY%
echo.
echo 在项目目录先执行一次：
echo     python -m venv .venv
echo     .venv\Scripts\python.exe -m pip install -r requirements.txt
echo.
pause
exit /b 1
