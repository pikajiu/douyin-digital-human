import pytest

from controller.llm_brain import LLMBrain


@pytest.mark.asyncio
async def test_local_fallback_replies():
    brain = LLMBrain(api_key="", room_title="测试直播间")

    r_price = await brain.reply_to_danmaku("小明", "一号链接多少钱？")
    assert r_price.source == "fallback"
    assert "小黄车" in r_price.text

    r_ship = await brain.reply_to_danmaku("小红", "什么时候发货？")
    assert r_ship.source == "fallback"
    assert "四十八小时" in r_ship.text

    r_gift = await brain.reply_to_danmaku("榜一大哥", "墨镜", event_type="gift")
    assert "感谢榜一大哥" in r_gift.text

    r_ai = await brain.reply_to_danmaku("路人", "你是数字人吗")
    assert "智能助手" in r_ai.text


@pytest.mark.asyncio
async def test_gemini_error_falls_back_gracefully(monkeypatch):
    brain = LLMBrain(api_key="fake-key", model="gemini-2.5-flash")

    async def boom(*args, **kwargs):
        raise RuntimeError("network_down")

    monkeypatch.setattr(brain, "_call_gemini", boom)
    reply = await brain.reply_to_danmaku("小张", "支持退货吗？")
    assert reply.source == "fallback"
    assert "七天无理由" in reply.text
    assert "network_down" in reply.error
