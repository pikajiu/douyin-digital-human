#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 2 ]; then
  echo "用法: $0 <输入视频.mp4> <输出标准化视频.mp4>"
  echo "说明: 将真人录制或 Google Flow 生成的视频标准化为 25fps、静音、竖屏 9:16 或原比例 H.264，适配 LiveTalking 形象制作。"
  exit 1
fi

INPUT="$1"
OUTPUT="$2"

# LiveTalking 官方要求底片素材为 25fps 且闭嘴静音
ffmpeg -y -i "$INPUT" \
  -r 25 \
  -an \
  -c:v libx264 -pix_fmt yuv420p -crf 18 -preset medium \
  "$OUTPUT"

echo "[OK] 已生成标准化底片视频：$OUTPUT"
