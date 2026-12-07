#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  echo "[INFO] 已自动创建 .env 配置文件，请按需编辑填入 LiveTalking 地址和 Gemini API Key。"
fi

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi

source .venv/bin/activate
pip install -q -r requirements.txt

echo "[INFO] 启动抖音数字人直播中控台：http://127.0.0.1:8090"
python -m controller.app
