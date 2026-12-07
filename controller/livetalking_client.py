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
        session_id: str | int = "",
        mock_mode: bool = True,
        timeout_sec: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.session_id = self._normalize_session_id(session_id)
        self._active_session_id: str = self.session_id
        self.mock_mode = mock_mode
        self.timeout_sec = timeout_sec
        self._mock_speaking_until: float = 0.0
        self._mock_history: list[dict[str, Any]] = []

    @staticmethod
    def _normalize_session_id(session_id: str | int | None) -> str:
        if session_id is None:
            return ""
        val = str(session_id).strip()
        if val.lower() in ("", "0", "auto"):
            return ""
        return val

    def update_connection(
        self,
        base_url: str | None = None,
        session_id: str | int | None = None,
        mock_mode: bool | None = None,
    ) -> None:
        if base_url is not None:
            self.base_url = base_url.rstrip("/")
            self._active_session_id = ""
        if session_id is not None:
            self.session_id = self._normalize_session_id(session_id)
            self._active_session_id = self.session_id
        if mock_mode is not None:
            self.mock_mode = mock_mode

    async def _discover_sessions(self, client: httpx.AsyncClient) -> list[dict[str, Any]]:
        try:
            resp = await client.get(f"{self.base_url}/api/admin/sessions")
            if resp.status_code == 200:
                body = resp.json()
                if body.get("code", 0) == 0:
                    sessions = body.get("data", {}).get("sessions", [])
                    if isinstance(sessions, list):
                        return sessions
        except Exception:
            pass
        return []

    async def _resolve_session_id(self, client: httpx.AsyncClient, force_refresh: bool = False) -> str:
        if self.session_id:
            return self.session_id
        if self._active_session_id and not force_refresh:
            return self._active_session_id
        sessions = await self._discover_sessions(client)
        if sessions:
            sid = str(sessions[0].get("sessionid", "")).strip()
            self._active_session_id = sid
            return sid
        self._active_session_id = ""
        return ""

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
                    "sessionid": self.session_id or "mock",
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

        url = f"{self.base_url}/human"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
                sid = await self._resolve_session_id(client, force_refresh=False)
                if not sid:
                    return SpeakResult(
                        ok=False,
                        mock=False,
                        text=text,
                        interrupt=interrupt,
                        status_code=404,
                        detail="no_active_session: 请先打开数字人画面页并点击 Start Connection",
                    )

                for attempt in range(2):
                    payload = {
                        "text": text,
                        "type": speech_type,
                        "interrupt": interrupt,
                        "sessionid": sid,
                    }
                    resp = await client.post(url, json=payload)
                    ok = 200 <= resp.status_code < 300
                    detail = resp.text[:200]
                    if ok:
                        try:
                            body = resp.json()
                            if isinstance(body, dict) and body.get("code", 0) != 0:
                                ok = False
                                msg = str(body.get("msg", detail))
                                if attempt == 0 and not self.session_id and "session not found" in msg.lower():
                                    sid = await self._resolve_session_id(client, force_refresh=True)
                                    if sid:
                                        continue
                                detail = msg
                        except Exception:
                            pass
                    return SpeakResult(
                        ok=ok,
                        mock=False,
                        text=text,
                        interrupt=interrupt,
                        status_code=resp.status_code,
                        detail=detail,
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
        return SpeakResult(
            ok=False,
            mock=False,
            text=text,
            interrupt=interrupt,
            status_code=404,
            detail="no_active_session",
        )

    async def is_speaking(self) -> bool:
        """Query whether LiveTalking is currently speaking."""
        if self.mock_mode:
            return time.monotonic() < self._mock_speaking_until

        url = f"{self.base_url}/is_speaking"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
                sid = await self._resolve_session_id(client, force_refresh=False)
                if not sid:
                    return False
                resp = await client.post(url, json={"sessionid": sid})
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("code", 0) == 0:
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
                "active_session_id": self.session_id or "mock",
                "active_sessions": 1,
                "speaking": time.monotonic() < self._mock_speaking_until,
            }

        speaking = False
        connected = False
        active_sessions = 0
        resolved_sid = self.session_id
        error = ""
        try:
            async with httpx.AsyncClient(timeout=min(5.0, self.timeout_sec)) as client:
                resp = await client.get(f"{self.base_url}/api/admin/sessions")
                if resp.status_code == 200:
                    connected = True
                    body = resp.json()
                    sessions = body.get("data", {}).get("sessions", []) if isinstance(body, dict) else []
                    active_sessions = len(sessions)
                    if not self.session_id and sessions:
                        resolved_sid = str(sessions[0].get("sessionid", "")).strip()
                        self._active_session_id = resolved_sid
                        speaking = bool(sessions[0].get("speaking", False))
                    elif self.session_id:
                        for s in sessions:
                            if str(s.get("sessionid", "")) == self.session_id:
                                speaking = bool(s.get("speaking", False))
                                break
                else:
                    # Fallback for older LiveTalking builds without /api/admin/sessions
                    resp2 = await client.post(
                        f"{self.base_url}/is_speaking",
                        json={"sessionid": self.session_id or 0},
                    )
                    connected = 200 <= resp2.status_code < 500
                    if resp2.status_code == 200:
                        body2 = resp2.json()
                        if body2.get("code", 0) == 0:
                            speaking = bool(body2.get("data", False))
                            active_sessions = 1
        except Exception as exc:
            error = str(exc)

        return {
            "connected": connected,
            "mock_mode": False,
            "base_url": self.base_url,
            "session_id": self.session_id,
            "active_session_id": resolved_sid,
            "active_sessions": active_sessions,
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
