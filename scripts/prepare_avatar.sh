#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 2 ]; then
  echo "用法: $0 <输入视频.mp4> <输出标准化视频.mp4> [去水印裁边比例，默认 0，例如 0.08]"
  echo "说明: 将真人录制或 AI 生成的视频标准化为 25fps、静音、H.264，可选裁掉边缘水印，适配 LiveTalking 形象制作。"
  exit 1
fi

INPUT="$1"
OUTPUT="$2"
CROP_MARGIN="${3:-0}"

VF_ARGS=()
if [ "$CROP_MARGIN" != "0" ] && [ "$CROP_MARGIN" != "0.0" ]; then
  VF_ARGS=(-vf "crop=trunc(iw*(1-2*${CROP_MARGIN})/2)*2:trunc(ih*(1-2*${CROP_MARGIN})/2)*2:(iw-ow)/2:(ih-oh)/2")
fi

# LiveTalking 官方要求底片素材为 25fps 且闭嘴静音
ffmpeg -y -i "$INPUT" \
  -r 25 \
  -an \
  "${VF_ARGS[@]}" \
  -c:v libx264 -pix_fmt yuv420p -crf 18 -preset medium \
  "$OUTPUT"

echo "[OK] 已生成标准化底片视频：$OUTPUT (crop_margin=${CROP_MARGIN})"
