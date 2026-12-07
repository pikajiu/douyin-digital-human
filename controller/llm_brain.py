from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class BrainReply:
    text: str
    source: str  # "gemini" | "fallback"
    error: str = ""


class LLMBrain:
    """Reply generator backed by Google Gemini API with zero-latency local fallback.

    Designed to work directly with the $10/month GenAI developer credits
    included in Google AI Pro via Google AI Studio API keys.
    """

    def __init__(
        self,
        api_key: str = "",
        model: str = "gemini-2.5-flash",
        persona: str = "",
        room_title: str = "直播间",
        timeout_sec: float = 12.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.model = model.strip() or "gemini-2.5-flash"
        self.persona = persona.strip()
        self.room_title = room_title.strip()
        self.timeout_sec = timeout_sec

    def update_config(
        self,
        api_key: str | None = None,
        model: str | None = None,
        persona: str | None = None,
        room_title: str | None = None,
    ) -> None:
        if api_key is not None:
            self.api_key = api_key.strip()
        if model is not None and model.strip():
            self.model = model.strip()
        if persona is not None:
            self.persona = persona.strip()
        if room_title is not None:
            self.room_title = room_title.strip()

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key)

    async def reply_to_danmaku(
        self,
        user: str,
        message: str,
        event_type: str = "chat",
        context_scripts: list[str] | None = None,
    ) -> BrainReply:
        """Generate a short, Douyin-compliant spoken reply for a viewer event."""
        if event_type == "gift":
            return BrainReply(
                text=f"非常感谢{user}送出的礼物，祝您天天开心，喜欢咱们直播间的点个关注哦！",
                source="fallback",
            )
        if event_type == "join":
            return BrainReply(
                text=f"欢迎{user}来到直播间，有什么想了解的直接打在公屏上就行。",
                source="fallback",
            )

        if self.api_key:
            try:
                reply = await self._call_gemini(user=user, message=message, context_scripts=context_scripts)
                if reply:
                    return BrainReply(text=reply, source="gemini")
            except Exception as exc:
                fallback = self._local_fallback(user=user, message=message)
                return BrainReply(text=fallback, source="fallback", error=str(exc))

        return BrainReply(text=self._local_fallback(user=user, message=message), source="fallback")

    async def _call_gemini(
        self,
        user: str,
        message: str,
        context_scripts: list[str] | None = None,
    ) -> str:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )
        context_block = ""
        if context_scripts:
            joined = "\n".join(f"- {s}" for s in context_scripts[:4])
            context_block = f"\n当前直播间核心话术参考：\n{joined}\n"

        prompt = (
            f"直播间名称：{self.room_title}\n"
            f"人设与合规要求：{self.persona}\n"
            f"{context_block}"
            f"观众【{user}】在公屏说：{message}\n"
            "请直接输出主播口播回复，不要带引号、不要带表情符号或舞台动作括号，控制在 45 个汉字以内："
        )
        payload: dict[str, Any] = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.7,
                "maxOutputTokens": 120,
            },
        }
        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        candidates = data.get("candidates") or []
        if not candidates:
            return ""
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts).strip()
        return text.strip("\"'“”")

    @staticmethod
    def _local_fallback(user: str, message: str) -> str:
        """Rule-based fallback when Gemini API key is unset or unreachable."""
        msg = message.lower()
        name = f"{user}" if user else "这位朋友"

        if any(k in msg for k in ("多少钱", "价格", "怎么卖", "几块", "贵不贵", "优惠")):
            return f"谢谢{name}提问，具体活动价和规格都在下方小黄车链接里明码标价，点进去就能看到哦。"
        if any(k in msg for k in ("发货", "快递", "几天", "物流", "多久到")):
            return f"回复一下{name}，正常拍下后四十八小时内按顺序发出，物流信息在订单里都可以实时查看。"
        if any(k in msg for k in ("售后", "退货", "退换", "质保", "保修")):
            return f"{name}放心，咱们支持七天无理由退换，收到有任何问题直接找店铺客服处理就行。"
        if any(k in msg for k in ("怎么用", "好用吗", "材质", "尺码", "适合")):
            return f"感谢{name}关注，这款日常用起来很顺手，详细参数和尺码表都写在详情页里了，也可以直接问我细节。"
        if any(k in msg for k in ("真人", "数字人", "ai", "机器人", "录播")):
            return f"哈喽{name}，我是直播间的智能助手，正在实时看公屏回复大家的问题，有任何疑问尽管问我哦。"

        return f"谢谢{name}的留言，我看到啦！大家有想了解的细节可以继续打在公屏上，喜欢的话帮忙点个关注。"
