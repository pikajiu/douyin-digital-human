"""Drop-in FFmpeg RTMP output for lipku/LiveTalking (no python_rtmpstream required).

Replaces /content/LiveTalking/streamout/rtmp.py when running in RTMP mode on Colab.
Feeds raw BGR24 video + PCM s16le 16kHz mono audio into FFmpeg via two FIFOs and
pushes H.264/AAC FLV to `opt.push_url` (e.g. local MediaMTX or Douyin RTMP).
"""

from __future__ import annotations

import os
import queue
import subprocess
import tempfile
import threading
import time
from typing import TYPE_CHECKING, Optional

import numpy as np

from registry import register
from streamout.base_output import BaseOutput
from utils.logger import logger

if TYPE_CHECKING:
    from avatars.base_avatar import BaseAvatar


@register("streamout", "rtmp")
class RTMPOutput(BaseOutput):
    """FFmpeg-based RTMP output (H.264 + AAC -> FLV)."""

    def __init__(self, opt=None, parent: Optional["BaseAvatar"] = None, **kwargs):
        super().__init__(opt, parent)
        self.push_url = getattr(opt, "push_url", "rtmp://127.0.0.1:1935/live/livestream")
        self.width = getattr(opt, "W", 450)
        self.height = getattr(opt, "H", 450)
        self.fps = getattr(opt, "fps", 25)
        self.bitrate = int(os.getenv("RTMP_BITRATE_KBPS", "650")) * 1000
        self.sample_rate = getattr(parent, "sample_rate", None) or getattr(opt, "sample_rate", 16000)

        self._started = False
        self._quit = False
        self._ffmpeg_proc: subprocess.Popen | None = None
        self._tmpdir: str | None = None
        self._v_fifo: str | None = None
        self._a_fifo: str | None = None
        self._v_queue: queue.Queue[bytes] = queue.Queue(maxsize=60)
        self._a_queue: queue.Queue[bytes] = queue.Queue(maxsize=120)
        self._v_thread: threading.Thread | None = None
        self._a_thread: threading.Thread | None = None
        self._starttime = 0.0
        self._totalframe = 0

    def start(self) -> None:
        self._quit = False

    @staticmethod
    def _has_nvenc() -> bool:
        try:
            res = subprocess.run(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=64x64:d=0.1",
                    "-c:v",
                    "h264_nvenc",
                    "-f",
                    "null",
                    "-",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            return res.returncode == 0
        except Exception:
            return False

    def _init_ffmpeg(self, height: int, width: int) -> None:
        self.height = height
        self.width = width
        # Ensure even dimensions for yuv420p / H.264
        out_w = width - (width % 2)
        out_h = height - (height % 2)

        self._tmpdir = tempfile.mkdtemp(prefix="lt_rtmp_")
        self._v_fifo = os.path.join(self._tmpdir, "video.fifo")
        self._a_fifo = os.path.join(self._tmpdir, "audio.fifo")
        os.mkfifo(self._v_fifo)
        os.mkfifo(self._a_fifo)

        vf_args: list[str] = []
        max_h = int(os.getenv("RTMP_MAX_HEIGHT", "0") or "0")
        if max_h > 0 and height > max_h:
            scaled_w = int(round(width * (max_h / height)))
            scaled_w = max(2, scaled_w - (scaled_w % 2))
            scaled_h = max(2, max_h - (max_h % 2))
            vf_args = ["-vf", f"scale={scaled_w}:{scaled_h}"]
        elif out_w != width or out_h != height:
            vf_args = ["-vf", f"scale={out_w}:{out_h}"]

        target_kbps = max(250, int(self.bitrate // 1000))
        maxrate_kbps = int(target_kbps * 1.15)
        bufsize_kbps = int(target_kbps * 2.0)
        audio_kbps = "32k" if target_kbps <= 350 else "48k"
        gop = max(self.fps, self.fps * 2)

        use_nvenc = self._has_nvenc()
        if use_nvenc:
            v_enc_args = [
                "-c:v", "h264_nvenc",
                "-preset", "p3",
                "-tune", "ll",
                "-rc", "cbr",
                "-profile:v", "main",
                "-pix_fmt", "yuv420p",
                "-b:v", f"{target_kbps}k",
                "-maxrate", f"{target_kbps}k",
                "-bufsize", f"{bufsize_kbps}k",
                "-g", str(gop),
                "-keyint_min", str(gop),
                "-forced-idr", "1",
                "-bf", "0",
            ]
        else:
            v_enc_args = [
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-tune", "zerolatency",
                "-profile:v", "main",
                "-level", "3.1",
                "-pix_fmt", "yuv420p",
                "-b:v", f"{target_kbps}k",
                "-maxrate", f"{maxrate_kbps}k",
                "-bufsize", f"{bufsize_kbps}k",
                "-g", str(gop),
                "-keyint_min", str(gop),
                "-sc_threshold", "0",
                "-bf", "0",
                "-threads", "2",
            ]

        cmd = [
            "ffmpeg",
            "-y",
            "-loglevel", "warning",
            "-fflags", "+genpts",
            "-thread_queue_size", "512",
            "-f", "rawvideo",
            "-pix_fmt", "bgr24",
            "-s", f"{width}x{height}",
            "-r", str(self.fps),
            "-i", self._v_fifo,
            "-thread_queue_size", "512",
            "-f", "s16le",
            "-ar", str(self.sample_rate),
            "-ac", "1",
            "-i", self._a_fifo,
            *vf_args,
            *v_enc_args,
            "-af", "aresample=async=1:first_pts=0",
            "-c:a", "aac",
            "-b:a", audio_kbps,
            "-ar", "44100",
            "-ac", "1",
            "-flvflags", "no_duration_filesize",
            "-f", "flv",
            self.push_url,
        ]
        log_file = open("/content/ffmpeg_rtmp.log", "w") if os.path.isdir("/content") else subprocess.DEVNULL
        self._ffmpeg_proc = subprocess.Popen(cmd, stdout=log_file, stderr=subprocess.STDOUT)

        self._v_thread = threading.Thread(
            target=self._pump_fifo, args=(self._v_fifo, self._v_queue, "video"), daemon=True
        )
        self._a_thread = threading.Thread(
            target=self._pump_fifo, args=(self._a_fifo, self._a_queue, "audio"), daemon=True
        )
        self._v_thread.start()
        self._a_thread.start()

        self._starttime = time.perf_counter()
        self._totalframe = 0
        self._started = True
        enc_name = "h264_nvenc" if use_nvenc else "libx264"
        logger.info(
            f"FFmpeg RTMP output started ({enc_name}, {target_kbps}k, gop={gop}) "
            f"-> {self.push_url} ({width}x{height}@{self.fps}fps)"
        )

    def _pump_fifo(self, path: str, q: queue.Queue[bytes], label: str) -> None:
        try:
            with open(path, "wb", buffering=0) as f:
                while not self._quit:
                    try:
                        chunk = q.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    if chunk is None:
                        break
                    f.write(chunk)
        except Exception as exc:
            if not self._quit:
                logger.warning(f"RTMP {label} fifo pump stopped: {exc}")

    def push_video_frame(self, frame) -> None:
        if not isinstance(frame, np.ndarray) or self._quit:
            return
        if not self._started:
            h, w = frame.shape[:2]
            self._init_ffmpeg(h, w)

        raw = np.ascontiguousarray(frame, dtype=np.uint8).tobytes()
        try:
            self._v_queue.put_nowait(raw)
        except queue.Full:
            try:
                self._v_queue.get_nowait()
                self._v_queue.put_nowait(raw)
            except queue.Empty:
                pass

        now = time.perf_counter()
        delay = self._starttime + self._totalframe * (1.0 / self.fps) - now
        if delay > 0:
            time.sleep(delay)
        elif delay < -0.5:
            self._starttime = now
            self._totalframe = 0
        self._totalframe += 1

    def push_audio_frame(self, frame, eventpoint=None) -> None:
        if not isinstance(frame, np.ndarray) or self._quit:
            return
        if frame.dtype != np.int16:
            frame = np.clip(frame * 32767.0, -32768, 32767).astype(np.int16)
        raw = np.ascontiguousarray(frame).tobytes()
        try:
            self._a_queue.put_nowait(raw)
        except queue.Full:
            try:
                self._a_queue.get_nowait()
                self._a_queue.put_nowait(raw)
            except queue.Empty:
                pass
        if self.parent and eventpoint is not None:
            self.parent.notify(eventpoint)

    def stop(self) -> None:
        self._quit = True
        if self._ffmpeg_proc:
            try:
                self._ffmpeg_proc.terminate()
            except Exception:
                pass
            self._ffmpeg_proc = None
        logger.info("FFmpeg RTMP output stopped")
