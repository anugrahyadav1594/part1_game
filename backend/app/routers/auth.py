from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..db import get_db
from ..models import User, Session as DbSession
from ..schemas import LoginRequest
from ..security import (verify_password, create_session, get_current_user, revoke_user_sessions,
                        active_player_session_exists, login_rate_limited, record_login_failure,
                        clear_login_failures, COOKIE_NAME, err)
from ..config import COOKIE_SECURE, SESSION_TTL_HOURS

router = APIRouter(prefix="/api/auth", tags=["auth"])


def user_payload(u: User):
    return {"id": u.id, "public_user_id": u.public_user_id, "name": u.name, "email": u.email,
            "role": u.role, "status": u.status}


@router.post("/login")
def login(req: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    key = f"{req.role}:{req.identifier}"
    if login_rate_limited(key):
        err("RATE_LIMITED", "Too many failed login attempts; try again later", 429)
    if req.role == "ADMIN":
        user = db.scalar(select(User).where(User.email == req.identifier, User.role == "ADMIN"))
    else:
        user = db.scalar(select(User).where(User.public_user_id == req.identifier, User.role == req.role))
        if user is None and req.identifier.isdigit():
            cand = db.get(User, int(req.identifier))
            user = cand if cand and cand.role == req.role else None
    if user is None or not verify_password(req.password, user.password_hash):
        record_login_failure(key)
        err("INVALID_CREDENTIALS", "Invalid credentials", 401)
    if user.status != "ACTIVE":
        record_login_failure(key)
        err("ACCOUNT_INACTIVE", f"Account is {user.status}; login not allowed", 403)
    if user.role == "PLAYER" and active_player_session_exists(db, user.id):
        err("ACTIVE_SESSION_EXISTS", "This player already has an active session on another device. "
                                     "An admin must terminate the existing session first.", 409)
    clear_login_failures(key)
    token = create_session(db, user, req.device_identifier)
    db.commit()
    response.set_cookie(COOKIE_NAME, token, httponly=True, secure=COOKIE_SECURE,
                        samesite="lax", max_age=SESSION_TTL_HOURS * 3600, path="/")
    return user_payload(user)


@router.post("/logout")
def logout(request: Request, response: Response, user: User = Depends(get_current_user),
           db: Session = Depends(get_db)):
    sess = getattr(request.state, "session", None)
    if sess is not None:
        from ..models import now_utc
        sess.revoked_at = now_utc()
        db.commit()
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@router.post("/refresh")
def refresh(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from datetime import timedelta
    from ..models import now_utc
    sess = request.state.session
    sess.expires_at = now_utc() + timedelta(hours=SESSION_TTL_HOURS)
    db.commit()
    return user_payload(user)


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return user_payload(user)
