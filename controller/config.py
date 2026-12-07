from __future__ import annotations

from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SCRIPTS_PATH = BASE_DIR / "data" / "scripts_sample.json"


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LiveTalking engine settings
    livetalking_base_url: str = Field(default="http://127.0.0.1:8010")
    livetalking_session_id: str = Field(default="")
    livetalking_mock_mode: bool = Field(default=True)
    livetalking_timeout_sec: float = Field(default=10.0)

    # Gemini API settings (works with Google AI Pro monthly $10 credits)
    gemini_api_key: str = Field(default="")
    gemini_model: str = Field(default="gemini-2.5-flash")
    gemini_timeout_sec: float = Field(default=12.0)

    # Room persona & scripts
    room_title: str = Field(default="好物精选直播间")
    anchor_persona: str = Field(
        default=(
            "你是一位亲切、专业、语速适中的抖音主播。"
            "回复必须简短口语化（控制在45字以内），自然回应观众问题，"
            "严禁使用“最、第一、绝对、100%、根治、国家级”等极限违禁词。"
        )
    )
    scripts_path: str = Field(default=str(DEFAULT_SCRIPTS_PATH))

    # Scheduler & anti-ban pacing
    loop_enabled: bool = Field(default=True)
    loop_min_interval_sec: float = Field(default=4.0)
    loop_max_interval_sec: float = Field(default=9.0)
    danmaku_interrupt_current: bool = Field(default=False)
    user_cooldown_sec: float = Field(default=12.0)
    enable_compliance_filter: bool = Field(default=True)

    # Douyin danmaku WebSocket bridge (optional)
    douyin_danmaku_ws_url: str = Field(default="")

    # Web server
    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8090)


def load_settings() -> Settings:
    return Settings()
