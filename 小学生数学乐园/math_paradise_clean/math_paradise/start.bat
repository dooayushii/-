@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo 请先安装 Python 3.11 或更新版本，并勾选 Add Python to PATH。
  pause
  exit /b 1
)
echo 启动后请打开 http://127.0.0.1:8000
echo 首次启动的管理员密码会显示在下方，请保存。
python server.py
pause
