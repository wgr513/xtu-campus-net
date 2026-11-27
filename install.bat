@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo   校园网自动连接 - 安装到本机
echo ============================================================
echo.

set "PYEXE="
for %%P in (
    "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
    "C:\Python313\python.exe"
    "C:\Python312\python.exe"
    "C:\Python311\python.exe"
    "C:\Python310\python.exe"
    "D:\conda\python.exe"
) do (
    if not defined PYEXE if exist %%P set "PYEXE=%%~P"
)
if not defined PYEXE (
    for /f "delims=" %%I in ('where python 2^>nul') do (
        if not defined PYEXE set "PYEXE=%%I"
    )
)
if not defined PYEXE (
    for /f "delims=" %%I in ('where py 2^>nul') do (
        if not defined PYEXE set "PYEXE=%%I"
    )
)

if not defined PYEXE (
    echo [错误] 没有找到 Python。
    echo        请先安装 Python 3.8 以上版本：https://www.python.org/downloads/
    echo        安装时记得勾选 "Add Python to PATH"。
    echo.
    pause
    exit /b 1
)

echo [1/4] 使用的 Python: %PYEXE%
"%PYEXE%" -c "import sys; print('      版本:', sys.version.split()[0])"
echo.

echo [2/4] 检查配置文件...
if exist "config.json" (
    echo        config.json 已存在，保留你现有的账号设置
) else (
    if exist "config.example.json" (
        copy /y "config.example.json" "config.json" >nul
        echo        已从模板创建 config.json
    ) else (
        "%PYEXE%" -c "import config; config.ensure_config(); print('       已生成默认 config.json')"
    )
    echo.
    echo        ^>^>^> 请打开 config.json 填写你的学号和密码，或运行 GUI 后在「账号设置」里填。
    echo.
)

echo [3/4] 创建桌面和开机自启快捷方式...
"%PYEXE%" -c "import os,sys,winreg; print('      正在创建...')"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$base = '%~dp0'.TrimEnd('\');" ^
  "$py = '%PYEXE%';" ^
  "$pw = Join-Path (Split-Path $py) 'pythonw.exe';" ^
  "if (-not (Test-Path $pw)) { $pw = $py };" ^
  "$desk = [Environment]::GetFolderPath('Desktop');" ^
  "$l1 = $ws.CreateShortcut((Join-Path $desk '校园网控制面板.lnk'));" ^
  "$l1.TargetPath = $pw;" ^
  "$l1.Arguments = '\"' + (Join-Path $base 'gui.py') + '\"';" ^
  "$l1.WorkingDirectory = $base;" ^
  "$l1.Description = '校园网自动连接 - 图形控制面板';" ^
  "$l1.Save();" ^
  "$l2 = $ws.CreateShortcut((Join-Path $desk '校园网自动连接.lnk'));" ^
  "$l2.TargetPath = 'wscript.exe';" ^
  "$l2.Arguments = '\"' + (Join-Path $base '_silent_start.vbs') + '\"';" ^
  "$l2.WorkingDirectory = $base;" ^
  "$l2.Description = '校园网自动连接 - 后台守护';" ^
  "$l2.Save();" ^
  "$startup = [Environment]::GetFolderPath('Startup');" ^
  "$l3 = $ws.CreateShortcut((Join-Path $startup '校园网自动连接.lnk'));" ^
  "$l3.TargetPath = 'wscript.exe';" ^
  "$l3.Arguments = '\"' + (Join-Path $base '_silent_start.vbs') + '\"';" ^
  "$l3.WorkingDirectory = $base;" ^
  "$l3.Save();" ^
  "Write-Host '      桌面: 校园网控制面板.lnk / 校园网自动连接.lnk';" ^
  "Write-Host '      开机自启: 已添加'"

if errorlevel 1 (
    echo        [警告] 快捷方式创建失败，但仍可手动运行 gui.py
)
echo.

echo [4/4] 启动守护进程...
start "" wscript.exe "%~dp0_silent_start.vbs"
timeout /t 3 /nobreak >nul

echo.
echo ============================================================
echo   安装完成
echo ============================================================
echo.
echo   桌面上的「校园网控制面板」= 看状态、改账号、手动重连
echo   桌面上的「校园网自动连接」= 直接启动后台守护
echo.
echo   如果还没填账号密码：
echo     双击「校园网控制面板」-^> 左侧「账号设置」-^> 填写 -^> 保存并重启守护
echo.
echo   日志位置: %~dp0logs\campus_net.log
echo.
pause
