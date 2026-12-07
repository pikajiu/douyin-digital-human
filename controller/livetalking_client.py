from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class SpeakResult:
    ok: bool
    mock: bool
    text: str
    interrupt: bool
    status_code: int = 200
    detail: str = ""


class LiveTalkingClient:
    """Async HTTP client for lipku/LiveTalking (/human, /is_speaking).

    Supports a built-in mock mode so users without a local GPU can fully test
    the scheduling, compliance, Gemini reply, and web console workflows before
    connecting to a Google Colab L4 instance.
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8010",
        session_id: int = 0,
        mock_mode: bool = True,
        timeout_sec: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.session_id = session_id
        self.mock_mode = mock_mode
        self.timeout_sec = timeout_sec
        self._mock_speaking_until: float = 0.0
        self._mock_history: list[dict[str, Any]] = []

    def update_connection(
        self,
        base_url: str | None = None,
        session_id: int | None = None,
        mock_mode: bool | None = None,
    ) -> None:
        if base_url is not None:
            self.base_url = base_url.rstrip("/")
        if session_id is not None:
            self.session_id = session_id
        if mock_mode is not None:
            self.mock_mode = mock_mode

    async def speak(
        self,
        text: str,
        interrupt: bool = False,
        speech_type: str = "echo",
    ) -> SpeakResult:
        """Send text to LiveTalking /human endpoint."""
        if self.mock_mode:
            # 模拟正常语速：约每秒 4.5 个字，最少 1.2 秒
            est_duration = max(1.2, min(18.0, len(text) / 4.5))
            now = time.monotonic()
            if interrupt or now >= self._mock_speaking_until:
                self._mock_speaking_until = now + est_duration
            else:
                self._mock_speaking_until += est_duration
            self._mock_history.append(
                {
                    "text": text,
                    "interrupt": interrupt,
                    "type": speech_type,
                    "sessionid": self.session_id,
                    "ts": time.time(),
                }
            )
            return SpeakResult(
                ok=True,
                mock=True,
                text=text,
                interrupt=interrupt,
                status_code=200,
                detail=f"mock_queued ({est_duration:.1f}s)",
            )

        payload = {
            "text": text,
            "type": speech_type,
            "interrupt": interrupt,
            "sessionid": self.session_id,
        }
        url = f"{self.base_url}/human"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
                resp = await client.post(url, json=payload)
                ok = 200 <= resp.status_code < 300
                return SpeakResult(
                    ok=ok,
                    mock=False,
                    text=text,
                    interrupt=interrupt,
                    status_code=resp.status_code,
                    detail=resp.text[:200],
                )
        except Exception as exc:
            return SpeakResult(
                ok=False,
                mock=False,
                text=text,
                interrupt=interrupt,
                status_code=0,
                detail=f"request_error: {exc}",
            )

    async def is_speaking(self) -> bool:
        """Query whether LiveTalking is currently speaking."""
        if self.mock_mode:
            return time.monotonic() < self._mock_speaking_until

        url = f"{self.base_url}/is_speaking"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
                resp = await client.post(url, json={"sessionid": self.session_id})
                if resp.status_code == 200:
                    data = resp.json()
                    return bool(data.get("data", False))
        except Exception:
            pass
        return False

    async def health_check(self) -> dict[str, Any]:
        """Check connectivity to LiveTalking backend."""
        if self.mock_mode:
            return {
                "connected": True,
                "mock_mode": True,
                "base_url": self.base_url,
                "session_id": self.session_id,
                "speaking": time.monotonic() < self._mock_speaking_until,
            }

        speaking = False
        connected = False
        error = ""
        try:
            async with httpx.AsyncClient(timeout=min(5.0, self.timeout_sec)) as client:
                resp = await client.post(
                    f"{self.base_url}/is_speaking",
                    json={"sessionid": self.session_id},
                )
                connected = 200 <= resp.status_code < 500
                if resp.status_code == 200:
                    speaking = bool(resp.json().get("data", False))
        except Exception as exc:
            error = str(exc)

        return {
            "connected": connected,
            "mock_mode": False,
            "base_url": self.base_url,
            "session_id": self.session_id,
            "speaking": speaking,
            "error": error,
        }

    async def wait_until_idle(self, max_wait_sec: float = 25.0, poll_interval: float = 0.5) -> None:
        """Wait until the avatar finishes current speech or timeout expires."""
        deadline = time.monotonic() + max_wait_sec
        while time.monotonic() < deadline:
            if not await self.is_speaking():
                return
            await asyncio.sleep(poll_interval)
