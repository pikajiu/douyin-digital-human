from __future__ import annotations

import ast
import importlib.util
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_rtmp_patch_module():
    # Stub LiveTalking internal imports so ffmpeg_rtmp_patch.py can be unit-tested standalone
    fake_registry = types.ModuleType("registry")
    fake_registry.register = lambda *_a, **_kw: (lambda cls: cls)

    fake_streamout = types.ModuleType("streamout")
    fake_base_output = types.ModuleType("streamout.base_output")

    class _BaseOutput:
        def __init__(self, opt=None, parent=None):
            self.opt = opt
            self.parent = parent

    fake_base_output.BaseOutput = _BaseOutput

    fake_utils = types.ModuleType("utils")
    fake_logger = types.ModuleType("utils.logger")
    fake_logger.logger = types.SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None)

    stubs = {
        "numpy": types.ModuleType("numpy"),
        "registry": fake_registry,
        "streamout": fake_streamout,
        "streamout.base_output": fake_base_output,
        "utils": fake_utils,
        "utils.logger": fake_logger,
    }
    saved = {k: sys.modules.get(k) for k in stubs}
    try:
        sys.modules.update(stubs)
        spec = importlib.util.spec_from_file_location(
            "ffmpeg_rtmp_patch", ROOT / "scripts" / "ffmpeg_rtmp_patch.py"
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


def test_build_video_filter_no_crop_no_scale():
    mod = _load_rtmp_patch_module()
    assert mod.RTMPOutput.build_video_filter(720, 1280, max_h=0, crop_margin=0.0) == []


def test_build_video_filter_watermark_crop_only():
    mod = _load_rtmp_patch_module()
    vf = mod.RTMPOutput.build_video_filter(720, 1280, max_h=0, crop_margin=0.08)
    assert vf == ["-vf", "crop=604:1074:58:103"]


def test_build_video_filter_watermark_crop_and_scale():
    mod = _load_rtmp_patch_module()
    vf = mod.RTMPOutput.build_video_filter(720, 1280, max_h=640, crop_margin=0.08)
    assert vf == ["-vf", "crop=604:1074:58:103,scale=360:640"]


def test_build_video_filter_clamps_extreme_crop():
    mod = _load_rtmp_patch_module()
    vf = mod.RTMPOutput.build_video_filter(400, 400, max_h=0, crop_margin=0.9)
    # Clamped to 0.25 -> keeps central 50% (200x200)
    assert vf == ["-vf", "crop=200:200:100:100"]


def test_colab_notebooks_valid_and_contain_voice_watermark_custom_avatar():
    notebooks = [
        ROOT / "colab" / "LiveTalking_Mobile_OneTap.ipynb",
        ROOT / "colab" / "LiveTalking_Douyin_OneClick.ipynb",
    ]
    for nb_path in notebooks:
        data = json.loads(nb_path.read_text(encoding="utf-8"))
        all_src = ""
        for cell in data["cells"]:
            if cell.get("cell_type") != "code":
                continue
            src = "".join(cell.get("source", []))
            all_src += "\n" + src
            lines = src.splitlines()
            if any(line.strip().startswith(("%%", "!")) for line in lines):
                continue
            ast.parse(src)

        assert "TTS_VOICE" in all_src, f"{nb_path.name} missing TTS_VOICE"
        assert "--REF_FILE" in all_src, f"{nb_path.name} missing --REF_FILE"
        assert "REMOVE_WATERMARK" in all_src, f"{nb_path.name} missing REMOVE_WATERMARK"
        assert "RTMP_CROP_MARGIN" in all_src, f"{nb_path.name} missing RTMP_CROP_MARGIN"
        assert "CUSTOM_VIDEO_SOURCE" in all_src, f"{nb_path.name} missing CUSTOM_VIDEO_SOURCE"
        assert "avatars.wav2lip.genavatar" in all_src, f"{nb_path.name} missing genavatar"
