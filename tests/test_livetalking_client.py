import asyncio
import httpx

from controller.livetalking_client import LiveTalkingClient


def test_livetalking_auto_discovers_uuid_session_and_checks_code(monkeypatch):
    calls = []

    class FakeResponse:
        def __init__(self, status_code: int, body: dict):
            self.status_code = status_code
            self._body = body
            self.text = str(body)

        def json(self):
            return self._body

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            calls.append(("GET", url, None))
            return FakeResponse(
                200,
                {
                    "code": 0,
                    "msg": "ok",
                    "data": {
                        "sessions": [
                            {"sessionid": "550e8400-e29b-41d4-a716-446655440000", "speaking": False}
                        ]
                    },
                },
            )

        async def post(self, url, json=None, **kwargs):
            calls.append(("POST", url, json))
            if json.get("sessionid") == "550e8400-e29b-41d4-a716-446655440000":
                return FakeResponse(200, {"code": 0, "msg": "ok"})
            return FakeResponse(200, {"code": -1, "msg": "session not found"})

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    async def run():
        client = LiveTalkingClient(base_url="http://127.0.0.1:8010", session_id="0", mock_mode=False)
        health = await client.health_check()
        assert health["connected"] is True
        assert health["active_sessions"] == 1
        assert health["active_session_id"] == "550e8400-e29b-41d4-a716-446655440000"

        res = await client.speak("欢迎来到直播间", interrupt=True)
        assert res.ok is True
        assert calls[-1][2]["sessionid"] == "550e8400-e29b-41d4-a716-446655440000"

    asyncio.run(run())
