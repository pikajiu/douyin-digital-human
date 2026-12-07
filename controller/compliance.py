from __future__ import annotations

import re
import time
from dataclasses import dataclass, field


# 抖音直播高危极限词/医疗夸大词 -> 安全合规替代词
DEFAULT_REPLACEMENTS: dict[str, str] = {
    "全网最低": "非常划算",
    "史无前例": "非常难得",
    "绝对有效": "体验很不错",
    "包治百病": "日常辅助调理",
    "根治": "改善",
    "药到病除": "舒缓不适",
    "国家级": "高标准",
    "世界级": "高品质",
    "全网第一": "很受欢迎",
    "第一名": "口碑很不错",
    "第一": "很靠前",
    "最好": "很不错",
    "最强": "很出色",
    "顶级": "优质",
    "极致": "出色",
    "唯一": "少见",
    "绝对": "基本",
    "100%": "高度",
    "百分之百": "高度",
    "永久": "长期",
    "秒杀全网": "限时福利",
    "假一赔十": "品质保障",
    "加微信": "看主页或联系客服",
    "加V": "联系店铺客服",
    "vx": "店铺客服",
    "微信": "店铺客服",
}

# 纯引流/恶意刷屏正则（直接丢弃，不让数字人念出来）
BLOCKED_DANMAKU_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(加|搜|联系).{0,3}(微|v|V|wx|WX|扣扣|qq|QQ)"),
    re.compile(r"(http|https|www\.)\S+", re.IGNORECASE),
    re.compile(r"\b\d{8,}\b"),  # 疑似手机号/微信号/QQ号
]


@dataclass
class ComplianceResult:
    original_text: str
    sanitized_text: str
    replaced_words: list[str] = field(default_factory=list)
    blocked: bool = False
    reason: str = ""


class ComplianceGuard:
    """Douyin live-stream text compliance filter and per-user rate limiter."""

    def __init__(
        self,
        enabled: bool = True,
        user_cooldown_sec: float = 12.0,
        max_speech_chars: int = 160,
        replacements: dict[str, str] | None = None,
    ) -> None:
        self.enabled = enabled
        self.user_cooldown_sec = max(0.0, user_cooldown_sec)
        self.max_speech_chars = max_speech_chars
        # 按词长降序排列，避免短词抢先替换破坏长词匹配
        source = replacements if replacements is not None else DEFAULT_REPLACEMENTS
        self._replacements = sorted(source.items(), key=lambda kv: len(kv[0]), reverse=True)
        self._user_last_ts: dict[str, float] = {}

    def check_incoming_danmaku(self, user: str, text: str, now: float | None = None) -> tuple[bool, str]:
        """Return (allowed, reason) for an incoming viewer comment."""
        cleaned = (text or "").strip()
        if not cleaned:
            return False, "empty"

        if self.enabled:
            for pattern in BLOCKED_DANMAKU_PATTERNS:
                if pattern.search(cleaned):
                    return False, "blocked_spam_or_offplatform"

        ts = time.monotonic() if now is None else now
        if self.user_cooldown_sec > 0 and user:
            last = self._user_last_ts.get(user)
            if last is not None and (ts - last) < self.user_cooldown_sec:
                return False, "user_cooldown"
            self._user_last_ts[user] = ts

        return True, "ok"

    def sanitize_output(self, text: str) -> ComplianceResult:
        """Sanitize outgoing speech text before sending it to LiveTalking."""
        original = (text or "").strip()
        if not original:
            return ComplianceResult(original, "", [], blocked=True, reason="empty")

        sanitized = re.sub(r"\s+", " ", original)
        replaced: list[str] = []

        if self.enabled:
            for bad, good in self._replacements:
                if bad in sanitized:
                    sanitized = sanitized.replace(bad, good)
                    replaced.append(f"{bad}->{good}")

        if len(sanitized) > self.max_speech_chars:
            sanitized = sanitized[: self.max_speech_chars - 1].rstrip("，,、 ") + "。"

        return ComplianceResult(
            original_text=original,
            sanitized_text=sanitized,
            replaced_words=replaced,
            blocked=False,
            reason="ok",
        )
