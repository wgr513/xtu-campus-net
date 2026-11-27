@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo   校园网自动连接 - 卸载
echo ============================================================
echo.

echo [1/4] 停止守护进程...
if exist "daemon.pid" (
    set /p PID=<"daemon.pid"
    if defined PID (
        taskkill /PID %PID% /F >nul 2>&1
        echo        已停止 PID %PID%
    )
) else (
    echo        守护进程未在运行
)
echo.

echo [2/4] 删除桌面快捷方式...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$desk = [Environment]::GetFolderPath('Desktop');" ^
  "$startup = [Environment]::GetFolderPath('Startup');" ^
  "@('校园网控制面板.lnk','校园网自动连接.lnk') | ForEach-Object {" ^
  "  $p = Join-Path $desk $_; if (Test-Path $p) { Remove-Item $p -Force; Write-Host ('      已删除: ' + $_) } }" ^
  "$p2 = Join-Path $startup '校园网自动连接.lnk';" ^
  "if (Test-Path $p2) { Remove-Item $p2 -Force; Write-Host '      已删除开机自启' }"
echo.

echo [3/4] 删除运行数据...
if exist "state.json" del /q "state.json"
if exist "daemon.pid" del /q "daemon.pid"
if exist "logs" (
    choice /c YN /n /m "      是否删除日志文件夹 logs? (Y/N) "
    if errorlevel 2 (
        echo        保留日志
    ) else (
        rmdir /s /q "logs"
        echo        已删除日志
    )
)
echo.

echo [4/4] 是否删除账号配置 config.json?
choice /c YN /n /m "      删除后需要重新填写账号密码 (Y/N) "
if errorlevel 2 (
    echo        已保留 config.json
) else (
    if exist "config.json" del /q "config.json"
    echo        已删除 config.json
)
echo.

echo ============================================================
echo   卸载完成
echo ============================================================
echo   程序文件仍在 %~dp0，可以直接删除整个文件夹
echo.
pause
