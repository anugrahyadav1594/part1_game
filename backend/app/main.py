import asyncio, hashlib, os
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from .db import engine, Base, SessionLocal, get_db
from .models import User, Session as DbSession
from .config import CORS_ORIGINS, ADMIN_EMAIL, ADMIN_PASSWORD, ADMIN_NAME, STATIC_DIR
from .security import hash_password, err
from .events import manager, EventCollector
from . import services as svc
from .routers import auth as auth_router, player as player_router, dmat as dmat_router, admin as admin_router


async def expiry_sweeper():
    """Backend-driven 30s expiry, independent of any client connection."""
    while True:
        try:
            db = SessionLocal()
            try:
                collector = EventCollector()
                n = svc.sweep_expired(db, collector)
                db.commit()
                if n:
                    await collector.flush()
            finally:
                db.close()
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        svc.ensure_competition(db)
        if ADMIN_EMAIL and ADMIN_PASSWORD and not db.scalar(select(User).where(User.role == "ADMIN")):
            db.add(User(public_user_id="A0001", name=ADMIN_NAME, email=ADMIN_EMAIL,
                        password_hash=hash_password(ADMIN_PASSWORD), role="ADMIN", status="ACTIVE"))
        db.commit()
    finally:
        db.close()
    task = asyncio.create_task(expiry_sweeper())
    app.state.sweeper = task
    yield
    task.cancel()


app = FastAPI(title="News-Based Trading Competition", version="1.0.0", lifespan=lifespan,
              description="Physically operated news-based trading competition. DB is the source of truth.")
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])
app.include_router(auth_router.router)
app.include_router(player_router.router)
app.include_router(dmat_router.router)
app.include_router(admin_router.router)


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/health")
def api_health():
    return {"ok": True}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: str | None = Query(default=None)):
    # Authenticate via session cookie (browser) or ?token= (non-browser clients).
    raw = token or websocket.cookies.get("session_token")
    if not raw:
        await websocket.close(code=1008)
        return
    db = SessionLocal()
    try:
        sess = db.scalar(select(DbSession).where(DbSession.token_hash == hashlib.sha256(raw.encode()).hexdigest()))
        if sess is None or sess.revoked_at is not None:
            await websocket.close(code=1008)
            return
        if svc.as_utc(sess.expires_at) <= svc.now_utc():
            await websocket.close(code=1008)
            return
        user_id, role = sess.user_id, db.get(User, sess.user_id).role
    finally:
        db.close()
    await websocket.accept()
    await manager.register(user_id, websocket)
    try:
        await websocket.send_text('{"id":0,"type":"CONNECTED","payload":{"role":"%s"}}' % role)
        while True:
            await websocket.receive_text()  # client pings / ignores; server pushes state changes
    except WebSocketDisconnect:
        pass
    finally:
        await manager.unregister(user_id, websocket)


# Optional: serve the exported Next.js frontend from the same origin (single-origin deployment).
_static = STATIC_DIR or ("frontend/out" if os.path.isdir("frontend/out") else None)
if _static and os.path.isdir(_static):
    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        for candidate in (os.path.join(_static, full_path),
                          os.path.join(_static, full_path + ".html"),
                          os.path.join(_static, full_path, "index.html")):
            if full_path and os.path.isfile(candidate):
                return FileResponse(candidate)
        index = os.path.join(_static, "index.html")
        if os.path.isfile(index):
            return FileResponse(index)
        return FileResponse(os.path.join(_static, "404.html")) if os.path.isfile(os.path.join(_static, "404.html")) else {"detail": "not found"}
