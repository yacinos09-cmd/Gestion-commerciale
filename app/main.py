"""Application FastAPI : API, WebSocket temps réel et interface web."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.requests import Request

from . import chat, config, contracts, db
from .realtime import hub
from .routes_admin import router as admin_router
from .routes_business import router as business_router
from .routes_mail import router as mail_router
from .routes_prospection import router as prospection_router
from .routes_reference import router as reference_router
from .security import user_from_token


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    contracts.ensure_schema()
    chat.ensure_schema()
    try:
        db.daily_backup()
    except Exception as exc:  # une sauvegarde ratée ne doit pas bloquer le démarrage
        print(f"[sauvegarde] échec : {exc}")
    task = asyncio.create_task(_meetings_watch())
    yield
    task.cancel()


def _close_due_meetings() -> None:
    with db.session() as conn:
        chat.finalize_due(conn)


async def _meetings_watch() -> None:
    """Termine automatiquement les réunions dont la durée est écoulée (et crée leur compte rendu PDF)."""
    while True:
        await asyncio.sleep(15)
        try:
            await asyncio.to_thread(_close_due_meetings)
        except Exception as exc:
            print(f"[réunions] {exc}")


app = FastAPI(title=config.APP_NAME, version=config.APP_VERSION, lifespan=lifespan,
              docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
app.include_router(admin_router)
app.include_router(business_router)
app.include_router(prospection_router)
app.include_router(mail_router)
app.include_router(reference_router)
app.include_router(contracts.router)
app.include_router(chat.router)


@app.exception_handler(ValueError)
async def value_error_handler(_: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.websocket("/ws")
async def websocket(ws: WebSocket) -> None:
    token = ws.query_params.get("token")
    with db.session() as conn:
        user = user_from_token(conn, token)
    if not user:
        await ws.close(code=4401)
        return
    await hub.connect(ws, user)
    try:
        while True:
            await ws.receive_text()  # ping du client
    except WebSocketDisconnect:
        pass
    finally:
        await hub.disconnect(ws)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": config.APP_VERSION}


app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(config.STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
