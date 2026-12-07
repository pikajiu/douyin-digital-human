import json
from pathlib import Path

from fastapi.testclient import TestClient

from controller.app import create_app
from controller.config import Settings
from controller.douyin_listener import DouyinDanmakuBridge


def test_api_end_to_end(tmp_path: Path):
    scripts_file = tmp_path / "scripts.json"
    cfg = Settings(
        livetalking_mock_mode=True,
        scripts_path=str(scripts_file),
        loop_enabled=True,
        user_cooldown_sec=0.0,
    )
    app = create_app(settings=cfg, auto_start_scheduler=False)

    with TestClient(app) as client:
        # 1. 控制台 HTML 正常返回
        res_html = client.get("/")
        assert res_html.status_code == 200
        assert "抖音数字人直播中控台" in res_html.text

        # 2. 状态接口
        res_st = client.get("/api/status")
        assert res_st.status_code == 200
        data = res_st.json()
        assert data["livetalking"]["mock_mode"] is True

        # 3. 话术 CRUD
        created = client.post(
            "/api/scripts",
            json={"title": "测试话术", "text": "大家好，欢迎光临！", "category": "测试"},
        ).json()
        assert created["id"].startswith("script_")

        listed = client.get("/api/scripts").json()
        assert len(listed) == 1

        toggled = client.patch(f"/api/scripts/{created['id']}", json={"enabled": False}).json()
        assert toggled["enabled"] is False

        # 4. 弹幕 Webhook 与模拟弹幕
        dm = client.post(
            "/api/danmaku",
            json={"user": "测试粉丝", "text": "多少钱？", "event_type": "chat"},
        ).json()
        assert dm["accepted"] is True
        assert "小黄车" in dm["reply"]

        sim = client.post("/api/danmaku/simulate").json()
        assert "simulated" in sim

        # 5. 真人插话（带违禁词过滤）
        sp = client.post(
            "/api/speak",
            json={"text": "今天绝对有效，全网第一！", "interrupt": True},
        ).json()
        assert sp["ok"] is True
        assert "全网第一" not in sp["sanitized_text"]

        # 6. 运行时更新配置
        cfg_res = client.post(
            "/api/config",
            json={"room_title": "AI科技好物间", "loop_enabled": False},
        ).json()
        assert cfg_res["brain"]["room_title"] == "AI科技好物间"
        assert cfg_res["scheduler"]["loop_enabled"] is False

        # 7. 删除话术
        del_res = client.delete(f"/api/scripts/{created['id']}").json()
        assert del_res["ok"] is True


def test_douyin_payload_parser():
    u, t, et = DouyinDanmakuBridge.parse_payload(
        json.dumps({"nickname": "小红", "content": "发什么快递", "type": "chat"})
    )
    assert (u, t, et) == ("小红", "发什么快递", "chat")

    u2, t2, et2 = DouyinDanmakuBridge.parse_payload(
        json.dumps({"user": "土豪", "msg": "火箭", "cmd": "gift"})
    )
    assert (u2, t2, et2) == ("土豪", "火箭", "gift")


def test_colab_notebook_is_valid_json():
    nb_path = Path(__file__).resolve().parent.parent / "colab" / "LiveTalking_Douyin_OneClick.ipynb"
    assert nb_path.exists()
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    assert len(nb["cells"]) >= 6
    assert nb["metadata"]["colab"]["gpuType"] == "L4"
