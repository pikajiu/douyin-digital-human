from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
import httpx
from pydantic import BaseModel, Field

from controller.compliance import ComplianceGuard
from controller.config import Settings, load_settings
from controller.douyin_listener import DouyinDanmakuBridge, pick_random_simulated_danmaku
from controller.livetalking_client import LiveTalkingClient
from controller.llm_brain import LLMBrain
from controller.script_scheduler import LiveBroadcastScheduler


STATIC_DIR = Path(__file__).resolve().parent / "static"


class ConnectionHub:
    """Broadcasts live controller log events to connected browser consoles."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, event: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_json(event)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)


class ManualSpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=300)
    interrupt: bool = True


class DanmakuRequest(BaseModel):
    user: str = Field(default="抖音观众", max_length=64)
    text: str = Field(..., min_length=1, max_length=300)
    event_type: str = Field(default="chat")


class ScriptCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=80)
    text: str = Field(..., min_length=1, max_length=400)
    category: str = Field(default="讲解", max_length=30)
    enabled: bool = True


class ScriptToggleRequest(BaseModel):
    enabled: bool


class RuntimeConfigUpdate(BaseModel):
    livetalking_base_url: str | None = None
    livetalking_session_id: str | int | None = None
    livetalking_mock_mode: bool | None = None
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    room_title: str | None = None
    anchor_persona: str | None = None
    loop_enabled: bool | None = None
    danmaku_interrupt_current: bool | None = None
    enable_compliance_filter: bool | None = None
    douyin_danmaku_ws_url: str | None = None


def create_app(settings: Settings | None = None, auto_start_scheduler: bool = True) -> FastAPI:
    cfg = settings or load_settings()
    hub = ConnectionHub()

    livetalking = LiveTalkingClient(
        base_url=cfg.livetalking_base_url,
        session_id=cfg.livetalking_session_id,
        mock_mode=cfg.livetalking_mock_mode,
        timeout_sec=cfg.livetalking_timeout_sec,
    )
    brain = LLMBrain(
        api_key=cfg.gemini_api_key,
        model=cfg.gemini_model,
        persona=cfg.anchor_persona,
        room_title=cfg.room_title,
        timeout_sec=cfg.gemini_timeout_sec,
    )
    compliance = ComplianceGuard(
        enabled=cfg.enable_compliance_filter,
        user_cooldown_sec=cfg.user_cooldown_sec,
    )
    scheduler = LiveBroadcastScheduler(
        livetalking=livetalking,
        brain=brain,
        compliance=compliance,
        scripts_path=Path(cfg.scripts_path),
        loop_enabled=cfg.loop_enabled,
        loop_min_interval_sec=cfg.loop_min_interval_sec,
        loop_max_interval_sec=cfg.loop_max_interval_sec,
        danmaku_interrupt_current=cfg.danmaku_interrupt_current,
        on_event=hub.broadcast,
    )
    danmaku_bridge = DouyinDanmakuBridge(
        ws_url=cfg.douyin_danmaku_ws_url,
        on_danmaku=scheduler.handle_danmaku,
        on_status=lambda msg: scheduler._emit_log("bridge", msg),
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if auto_start_scheduler:
            await scheduler.start()
            await danmaku_bridge.start()
        try:
            yield
        finally:
            await danmaku_bridge.stop()
            await scheduler.stop()

    app = FastAPI(title="抖音数字人直播中控系统", version="1.0.0", lifespan=lifespan)
    app.state.settings = cfg
    app.state.livetalking = livetalking
    app.state.brain = brain
    app.state.compliance = compliance
    app.state.scheduler = scheduler
    app.state.danmaku_bridge = danmaku_bridge
    app.state.hub = hub

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/player")
    async def player() -> FileResponse:
        return FileResponse(STATIC_DIR / "player.html")

    @app.get("/api/stream-info")
    async def stream_info() -> dict[str, Any]:
        return {
            "ws_flv_path": "/ws/live.flv",
            "hls_fallback_url": os.getenv("HLS_PUBLIC_URL", "").strip() or "/hls/index.m3u8",
            "rtmp_source": os.getenv("RTMP_SOURCE_URL", "rtmp://127.0.0.1:1935/live/livestream").strip(),
        }

    @app.get("/hls/{subpath:path}")
    async def proxy_hls(subpath: str) -> Response:
        hls_upstream = os.getenv("HLS_UPSTREAM_URL", "http://127.0.0.1:8888/live/livestream").rstrip("/")
        target = f"{hls_upstream}/{subpath.lstrip('/')}"
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                r = await client.get(target)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"hls_upstream_error: {exc}") from exc
        if r.status_code != 200:
            raise HTTPException(status_code=r.status_code, detail="hls_not_ready")
        ctype = r.headers.get("content-type", "application/octet-stream")
        return Response(content=r.content, media_type=ctype, headers={"Cache-Control": "no-cache"})

    @app.websocket("/ws/live.flv")
    async def ws_live_flv(ws: WebSocket) -> None:
        await ws.accept()
        rtmp_url = os.getenv("RTMP_SOURCE_URL", "rtmp://127.0.0.1:1935/live/livestream").strip()
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-fflags",
                "nobuffer",
                "-i",
                rtmp_url,
                "-c",
                "copy",
                "-flvflags",
                "no_duration_filesize",
                "-f",
                "flv",
                "pipe:1",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            assert proc.stdout is not None
            while True:
                chunk = await proc.stdout.read(4096)
                if not chunk:
                    break
                await ws.send_bytes(chunk)
        except (WebSocketDisconnect, ConnectionResetError, BrokenPipeError):
            pass
        except Exception:
            pass
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

    @app.get("/api/status")
    async def get_status() -> dict[str, Any]:
        lt_health = await livetalking.health_check()
        return {
            "livetalking": lt_health,
            "scheduler": scheduler.get_status(),
            "brain": {
                "has_api_key": brain.has_api_key,
                "model": brain.model,
                "room_title": brain.room_title,
            },
            "danmaku_bridge": {
                "ws_url": danmaku_bridge.ws_url,
                "connected": danmaku_bridge.connected,
            },
        }

    @app.get("/api/logs")
    async def get_logs() -> list[dict[str, Any]]:
        return scheduler.get_logs()

    @app.post("/api/scheduler/start")
    async def start_scheduler() -> dict[str, Any]:
        await scheduler.start()
        return {"ok": True, "running": True}

    @app.post("/api/scheduler/stop")
    async def stop_scheduler() -> dict[str, Any]:
        await scheduler.stop()
        return {"ok": True, "running": False}

    @app.post("/api/speak")
    async def manual_speak(req: ManualSpeakRequest) -> dict[str, Any]:
        return await scheduler.manual_speak(text=req.text, interrupt=req.interrupt)

    @app.post("/api/danmaku")
    async def receive_danmaku(req: DanmakuRequest) -> dict[str, Any]:
        return await scheduler.handle_danmaku(user=req.user, text=req.text, event_type=req.event_type)

    @app.post("/api/danmaku/simulate")
    async def simulate_danmaku() -> dict[str, Any]:
        user, text, event_type = pick_random_simulated_danmaku()
        res = await scheduler.handle_danmaku(user=user, text=text, event_type=event_type)
        return {"simulated": {"user": user, "text": text, "event_type": event_type}, "result": res}

    @app.get("/api/scripts")
    async def list_scripts() -> list[dict[str, Any]]:
        return [asdict(s) for s in scheduler.scripts]

    @app.post("/api/scripts")
    async def create_script(req: ScriptCreateRequest) -> dict[str, Any]:
        script = scheduler.add_script(
            title=req.title,
            text=req.text,
            category=req.category,
            enabled=req.enabled,
        )
        return asdict(script)

    @app.patch("/api/scripts/{script_id}")
    async def toggle_script(script_id: str, req: ScriptToggleRequest) -> dict[str, Any]:
        updated = scheduler.toggle_script(script_id=script_id, enabled=req.enabled)
        if updated is None:
            raise HTTPException(status_code=404, detail="script_not_found")
        return asdict(updated)

    @app.delete("/api/scripts/{script_id}")
    async def delete_script(script_id: str) -> dict[str, Any]:
        ok = scheduler.delete_script(script_id=script_id)
        if not ok:
            raise HTTPException(status_code=404, detail="script_not_found")
        return {"ok": True, "deleted": script_id}

    @app.post("/api/config")
    async def update_config(req: RuntimeConfigUpdate) -> dict[str, Any]:
        livetalking.update_connection(
            base_url=req.livetalking_base_url,
            session_id=req.livetalking_session_id,
            mock_mode=req.livetalking_mock_mode,
        )
        brain.update_config(
            api_key=req.gemini_api_key,
            model=req.gemini_model,
            persona=req.anchor_persona,
            room_title=req.room_title,
        )
        if req.loop_enabled is not None:
            scheduler.loop_enabled = req.loop_enabled
        if req.danmaku_interrupt_current is not None:
            scheduler.danmaku_interrupt_current = req.danmaku_interrupt_current
        if req.enable_compliance_filter is not None:
            compliance.enabled = req.enable_compliance_filter
        if req.douyin_danmaku_ws_url is not None:
            await danmaku_bridge.update_url(req.douyin_danmaku_ws_url)

        await scheduler._emit_log("system", "运行时配置已更新")
        return await get_status()

    @app.websocket("/ws/logs")
    async def ws_logs(ws: WebSocket) -> None:
        await hub.connect(ws)
        try:
            for item in scheduler.get_logs()[-30:]:
                await ws.send_json(item)
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            hub.disconnect(ws)
        except Exception:
            hub.disconnect(ws)

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    settings = load_settings()
    uvicorn.run("controller.app:app", host=settings.host, port=settings.port, reload=False)
