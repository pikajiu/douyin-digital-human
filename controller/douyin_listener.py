from __future__ import annotations

import asyncio
import json
import random
from typing import Any, Awaitable, Callable

import websockets


SAMPLE_SIMULATED_DANMAKU: list[tuple[str, str, str]] = [
    ("小晴天", "主播你好，一号链接多少钱呀？", "chat"),
    ("爱喝奶茶的猫", "今天下单什么时候发货？", "chat"),
    ("风清扬", "请问支持七天无理由退换吗？", "chat"),
    ("数码控阿杰", "这个是真人还是数字人主播呀？", "chat"),
    ("努力搬砖中", "刚进直播间，具体怎么用能再讲下吗？", "chat"),
    ("锦鲤附体", "送出小心心", "gift"),
]


class DouyinDanmakuBridge:
    """Connects to an external Douyin danmaku WebSocket relay (e.g. DouyinLiveWebFetcher)
    with auto-reconnect and flexible JSON payload parsing.
    """

    def __init__(
        self,
        ws_url: str,
        on_danmaku: Callable[[str, str, str], Awaitable[Any]],
        on_status: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self.ws_url = ws_url.strip()
        self.on_danmaku = on_danmaku
        self.on_status = on_status
        self.connected = False
        self._running = False
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if not self.ws_url or self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._listen_loop(), name="douyin_ws_bridge")

    async def stop(self) -> None:
        self._running = False
        self.connected = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def update_url(self, ws_url: str) -> None:
        await self.stop()
        self.ws_url = ws_url.strip()
        if self.ws_url:
            await self.start()

    async def _listen_loop(self) -> None:
        backoff = 2.0
        while self._running and self.ws_url:
            try:
                async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=10) as ws:
                    self.connected = True
                    backoff = 2.0
                    if self.on_status:
                        await self.on_status(f"已连接抖音弹幕源：{self.ws_url}")
                    async for raw in ws:
                        user, text, event_type = self.parse_payload(raw)
                        if text:
                            await self.on_danmaku(user, text, event_type)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.connected = False
                if self.on_status:
                    await self.on_status(f"弹幕源连接断开（{exc}），{backoff:.0f}秒后重连")
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 1.5)

    @staticmethod
    def parse_payload(raw: str | bytes) -> tuple[str, str, str]:
        """Parse common JSON formats emitted by open-source Douyin danmaku relays."""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="ignore")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return "观众", raw.strip(), "chat"

        if not isinstance(data, dict):
            return "观众", str(data), "chat"

        # 兼容常见字段命名：user/nickname/uname, content/text/msg, type/cmd/method
        user = (
            data.get("user")
            or data.get("nickname")
            or data.get("uname")
            or (data.get("data") or {}).get("user")
            or "观众"
        )
        text = (
            data.get("content")
            or data.get("text")
            or data.get("msg")
            or data.get("message")
            or (data.get("data") or {}).get("content")
            or ""
        )
        raw_type = str(data.get("type") or data.get("event_type") or data.get("cmd") or "chat").lower()
        if "gift" in raw_type or "礼物" in raw_type:
            event_type = "gift"
        elif "join" in raw_type or "member" in raw_type or "enter" in raw_type:
            event_type = "join"
        else:
            event_type = "chat"

        return str(user), str(text).strip(), event_type


def pick_random_simulated_danmaku() -> tuple[str, str, str]:
    return random.choice(SAMPLE_SIMULATED_DANMAKU)
