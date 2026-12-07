@echo off
cd /d %~dp0\..

if not exist .env (
  if exist .env.example (
    copy .env.example .env >nul
    echo [INFO] 已自动创建 .env 配置文件，请按需编辑。
  )
)

if not exist .venv (
  python -m venv .venv
)

call .venv\Scripts\activate.bat
pip install -q -r requirements.txt

echo [INFO] 启动抖音数字人直播中控台：http://127.0.0.1:8090
python -m controller.app
pause
