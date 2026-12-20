"""FastAPI 入口：装配路由、静态资源、WebSocket 实时推送。"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import api, db, engine, events
from . import scripts as scripting
from .config import WEB_DIR


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    engine.runtime.start()
    scripting.manager.start()
    events.start_hold_guard()        # 按住（jog）deadman 守护：超时自动写 0
    yield
    scripting.manager.stop()
    engine.runtime.stop()


app = FastAPI(title="NE 工业数据大屏", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api.router)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            await websocket.send_json(engine.runtime.snapshot())
            await asyncio.sleep(1.0)
    except WebSocketDisconnect:
        pass
    except Exception:                       # noqa: BLE001
        try:
            await websocket.close()
        except Exception:                   # noqa: BLE001
            pass


@app.get("/health")
def health():
    snap = engine.runtime.snapshot()
    online = sum(1 for d in snap["devices"].values() if d.get("status") == "online")
    return {"ok": True, "devices": len(snap["devices"]), "online": online, "tags": len(snap["values"])}


for _sub in ("vendor", "js", "css", "img"):
    _dir = WEB_DIR / _sub
    if _dir.exists():
        app.mount(f"/{_sub}", StaticFiles(directory=str(_dir)), name=_sub)


@app.get("/")
def index():
    return FileResponse(str(WEB_DIR / "index.html"))


@app.get("/admin")
def admin():
    return FileResponse(str(WEB_DIR / "admin.html"))


@app.get("/editor")
@app.get("/editor.html")
def editor():
    """可视化拖拽编辑器（独立页面，避免和后台单页混在一起）"""
    return FileResponse(str(WEB_DIR / "editor.html"))


@app.get("/wizard")
@app.get("/wizard.html")
def wizard_page():
    """建屏向导：选场景 → 选数据源 → 预览生成；也支持粘贴屏幕规格 JSON。"""
    return FileResponse(str(WEB_DIR / "wizard.html"))


@app.get("/favicon.ico")
def favicon():
    icon = WEB_DIR / "img" / "favicon.ico"
    if icon.exists():
        return FileResponse(str(icon))
    return Response(status_code=204)