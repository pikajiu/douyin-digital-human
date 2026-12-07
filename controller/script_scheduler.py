from __future__ import annotations

import asyncio
import json
import random
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from controller.compliance import ComplianceGuard
from controller.livetalking_client import LiveTalkingClient
from controller.llm_brain import LLMBrain


@dataclass
class BroadcastScript:
    id: str
    title: str
    text: str
    category: str = "讲解"
    enabled: bool = True


@dataclass
class SpeechTask:
    id: str
    source: str  # "manual" | "danmaku" | "loop"
    text: str
    priority: int  # 0=manual(highest), 1=danmaku, 2=loop
    interrupt: bool = False
    user: str = ""
    raw_danmaku: str = ""
    created_at: float = field(default_factory=time.time)


class LiveBroadcastScheduler:
    """Orchestrates looped scripts, priority danmaku Q&A, and manual takeover."""

    def __init__(
        self,
        livetalking: LiveTalkingClient,
        brain: LLMBrain,
        compliance: ComplianceGuard,
        scripts_path: Path,
        loop_enabled: bool = True,
        loop_min_interval_sec: float = 4.0,
        loop_max_interval_sec: float = 9.0,
        danmaku_interrupt_current: bool = False,
        on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.livetalking = livetalking
        self.brain = brain
        self.compliance = compliance
        self.scripts_path = scripts_path
        self.loop_enabled = loop_enabled
        self.loop_min_interval_sec = max(1.0, loop_min_interval_sec)
        self.loop_max_interval_sec = max(self.loop_min_interval_sec, loop_max_interval_sec)
        self.danmaku_interrupt_current = danmaku_interrupt_current
        self.on_event = on_event

        self.scripts: list[BroadcastScript] = []
        self._loop_index = 0
        self._priority_queue: deque[SpeechTask] = deque()
        self._logs: deque[dict[str, Any]] = deque(maxlen=150)
        self._running = False
        self._worker_task: asyncio.Task[None] | None = None
        self._wake_event = asyncio.Event()
        self._stats = {
            "total_spoken": 0,
            "danmaku_received": 0,
            "danmaku_replied": 0,
            "danmaku_filtered": 0,
            "compliance_replacements": 0,
            "manual_takeovers": 0,
        }

        self.load_scripts()

    def load_scripts(self) -> list[BroadcastScript]:
        if self.scripts_path.exists():
            raw = json.loads(self.scripts_path.read_text(encoding="utf-8"))
            self.scripts = [BroadcastScript(**item) for item in raw]
        else:
            self.scripts = []
        return self.scripts

    def save_scripts(self) -> None:
        self.scripts_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [asdict(s) for s in self.scripts]
        self.scripts_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def add_script(self, title: str, text: str, category: str = "讲解", enabled: bool = True) -> BroadcastScript:
        script = BroadcastScript(
            id=f"script_{uuid.uuid4().hex[:8]}",
            title=title.strip() or "未命名话术",
            text=text.strip(),
            category=category.strip() or "讲解",
            enabled=enabled,
        )
        self.scripts.append(script)
        self.save_scripts()
        return script

    def delete_script(self, script_id: str) -> bool:
        before = len(self.scripts)
        self.scripts = [s for s in self.scripts if s.id != script_id]
        if len(self.scripts) != before:
            self.save_scripts()
            return True
        return False

    def toggle_script(self, script_id: str, enabled: bool) -> BroadcastScript | None:
        for s in self.scripts:
            if s.id == script_id:
                s.enabled = enabled
                self.save_scripts()
                return s
        return None

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._worker_task = asyncio.create_task(self._run_loop(), name="broadcast_scheduler")
        await self._emit_log("system", "直播调度引擎已启动")

    async def stop(self) -> None:
        self._running = False
        self._wake_event.set()
        if self._worker_task:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
            self._worker_task = None
        await self._emit_log("system", "直播调度引擎已停止")

    async def manual_speak(self, text: str, interrupt: bool = True) -> dict[str, Any]:
        """Immediate human takeover speech with highest priority."""
        comp = self.compliance.sanitize_output(text)
        if comp.blocked:
            return {"ok": False, "reason": comp.reason}

        if comp.replaced_words:
            self._stats["compliance_replacements"] += len(comp.replaced_words)

        self._stats["manual_takeovers"] += 1
        task = SpeechTask(
            id=f"manual_{uuid.uuid4().hex[:8]}",
            source="manual",
            text=comp.sanitized_text,
            priority=0,
            interrupt=interrupt,
        )
        # 插到队首
        self._priority_queue.appendleft(task)
        self._wake_event.set()
        await self._emit_log(
            "manual",
            f"真人接管插话：{comp.sanitized_text}",
            extra={"replaced_words": comp.replaced_words, "interrupt": interrupt},
        )
        return {
            "ok": True,
            "task_id": task.id,
            "sanitized_text": comp.sanitized_text,
            "replaced_words": comp.replaced_words,
        }

    async def handle_danmaku(self, user: str, text: str, event_type: str = "chat") -> dict[str, Any]:
        """Process incoming Douyin danmaku, generate AI reply, and queue it."""
        self._stats["danmaku_received"] += 1
        allowed, reason = self.compliance.check_incoming_danmaku(user=user, text=text)
        if not allowed:
            self._stats["danmaku_filtered"] += 1
            await self._emit_log(
                "danmaku_filtered",
                f"已过滤弹幕 [{user}]: {text} ({reason})",
            )
            return {"accepted": False, "reason": reason}

        context_texts = [s.text for s in self.scripts if s.enabled]
        brain_reply = await self.brain.reply_to_danmaku(
            user=user,
            message=text,
            event_type=event_type,
            context_scripts=context_texts,
        )
        comp = self.compliance.sanitize_output(brain_reply.text)
        if comp.blocked:
            return {"accepted": False, "reason": comp.reason}

        if comp.replaced_words:
            self._stats["compliance_replacements"] += len(comp.replaced_words)

        task = SpeechTask(
            id=f"dm_{uuid.uuid4().hex[:8]}",
            source="danmaku",
            text=comp.sanitized_text,
            priority=1,
            interrupt=self.danmaku_interrupt_current,
            user=user,
            raw_danmaku=text,
        )
        self._priority_queue.append(task)
        self._stats["danmaku_replied"] += 1
        self._wake_event.set()
        await self._emit_log(
            "danmaku",
            f"观众 [{user}]：{text} → AI({brain_reply.source})：{comp.sanitized_text}",
            extra={"replaced_words": comp.replaced_words, "llm_error": brain_reply.error},
        )
        return {
            "accepted": True,
            "task_id": task.id,
            "reply": comp.sanitized_text,
            "reply_source": brain_reply.source,
            "replaced_words": comp.replaced_words,
        }

    def next_loop_task(self) -> SpeechTask | None:
        enabled_scripts = [s for s in self.scripts if s.enabled and s.text.strip()]
        if not enabled_scripts:
            return None
        script = enabled_scripts[self._loop_index % len(enabled_scripts)]
        self._loop_index += 1
        comp = self.compliance.sanitize_output(script.text)
        if comp.blocked:
            return None
        if comp.replaced_words:
            self._stats["compliance_replacements"] += len(comp.replaced_words)
        return SpeechTask(
            id=f"loop_{uuid.uuid4().hex[:8]}",
            source="loop",
            text=comp.sanitized_text,
            priority=2,
            interrupt=False,
        )

    async def process_one_turn(self) -> bool:
        """Execute one speech turn if anything is queued or loop is enabled.

        Exposed as a public method so tests can deterministically drive turns.
        """
        task: SpeechTask | None = None
        if self._priority_queue:
            task = self._priority_queue.popleft()
        elif self.loop_enabled:
            task = self.next_loop_task()

        if task is None:
            return False

        if not task.interrupt:
            await self.livetalking.wait_until_idle(max_wait_sec=20.0, poll_interval=0.4)

        result = await self.livetalking.speak(text=task.text, interrupt=task.interrupt, speech_type="echo")
        if result.ok:
            self._stats["total_spoken"] += 1
            await self._emit_log(
                "spoken",
                f"[{task.source}] 已发送播报：{task.text}",
                extra={"mock": result.mock, "detail": result.detail},
            )
        else:
            await self._emit_log(
                "error",
                f"发送 LiveTalking 失败 (status={result.status_code}): {result.detail}",
            )
        return result.ok

    async def _run_loop(self) -> None:
        while self._running:
            self._wake_event.clear()
            did_work = await self.process_one_turn()
            if not self._running:
                break

            # 如果还有优先弹幕/插话，快速继续；否则按防风控随机间隔停顿
            if self._priority_queue:
                await asyncio.sleep(0.3)
                continue

            wait_sec = (
                random.uniform(self.loop_min_interval_sec, self.loop_max_interval_sec)
                if did_work
                else 1.5
            )
            try:
                await asyncio.wait_for(self._wake_event.wait(), timeout=wait_sec)
            except asyncio.TimeoutError:
                pass

    async def _emit_log(self, level: str, message: str, extra: dict[str, Any] | None = None) -> None:
        entry = {
            "ts": time.strftime("%H:%M:%S"),
            "level": level,
            "message": message,
            "extra": extra or {},
        }
        self._logs.append(entry)
        if self.on_event:
            try:
                await self.on_event(entry)
            except Exception:
                pass

    def get_logs(self) -> list[dict[str, Any]]:
        return list(self._logs)

    def get_status(self) -> dict[str, Any]:
        return {
            "running": self._running,
            "loop_enabled": self.loop_enabled,
            "queue_size": len(self._priority_queue),
            "scripts_count": len(self.scripts),
            "enabled_scripts_count": sum(1 for s in self.scripts if s.enabled),
            "danmaku_interrupt_current": self.danmaku_interrupt_current,
            "compliance_enabled": self.compliance.enabled,
            "stats": dict(self._stats),
        }
