from pathlib import Path

import pytest

from controller.compliance import ComplianceGuard
from controller.livetalking_client import LiveTalkingClient
from controller.llm_brain import LLMBrain
from controller.script_scheduler import LiveBroadcastScheduler


@pytest.mark.asyncio
async def test_scheduler_priority_and_loop(tmp_path: Path):
    scripts_file = tmp_path / "scripts.json"
    lt = LiveTalkingClient(mock_mode=True)
    brain = LLMBrain(api_key="")
    guard = ComplianceGuard(enabled=True, user_cooldown_sec=0.0)

    sched = LiveBroadcastScheduler(
        livetalking=lt,
        brain=brain,
        compliance=guard,
        scripts_path=scripts_file,
        loop_enabled=True,
    )
    sched.add_script("开场", "欢迎大家来到直播间", category="开场")
    sched.add_script("卖点", "这款做工扎实，性价比很高", category="讲解")

    # 弹幕入队后，应优先于循环话术播报
    dm_res = await sched.handle_danmaku("小李", "什么时候发货？")
    assert dm_res["accepted"] is True

    # 真人紧急插话应插到队首（优先于弹幕）
    manual_res = await sched.manual_speak("注意：一号链接只剩最后十单，全网最低！", interrupt=True)
    assert manual_res["ok"] is True
    assert "全网最低" not in manual_res["sanitized_text"]

    # 第一轮应播报真人插话
    assert await sched.process_one_turn() is True
    assert "最后十单" in lt._mock_history[-1]["text"]
    assert lt._mock_history[-1]["interrupt"] is True

    # 重置 mock 计时，避免测试等待
    lt._mock_speaking_until = 0.0

    # 第二轮应播报弹幕回复
    assert await sched.process_one_turn() is True
    assert "四十八小时" in lt._mock_history[-1]["text"]

    lt._mock_speaking_until = 0.0

    # 第三轮队列空了，回退到循环话术
    assert await sched.process_one_turn() is True
    assert "欢迎大家来到直播间" in lt._mock_history[-1]["text"]
