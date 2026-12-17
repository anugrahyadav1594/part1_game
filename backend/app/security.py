import hashlib, secrets, threading, time
from datetime import timedelta
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session
from .db import get_db
from .config import SESSION_TTL_HOURS
from .models import User, Session as DbSession, now_utc

_ph = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=2)
COOKIE_NAME = "session_token"


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, pw)
    except (VerifyMismatchError, VerificationError, Exception):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User, device: str | None = None) -> str:
    raw = secrets.token_urlsafe(48)
    db.add(DbSession(user_id=user.id, token_hash=token_hash(raw), device_identifier=device,
                     expires_at=now_utc() + timedelta(hours=SESSION_TTL_HOURS)))
    db.flush()
    return raw


def active_player_session_exists(db: Session, user_id: int) -> bool:
    now = now_utc()
    row = db.scalar(select(DbSession).where(DbSession.user_id == user_id,
                                            DbSession.revoked_at.is_(None),
                                            DbSession.expires_at > now))
    return row is not None


def revoke_user_sessions(db: Session, user_id: int):
    now = now_utc()
    for s in db.scalars(select(DbSession).where(DbSession.user_id == user_id, DbSession.revoked_at.is_(None))):
        s.revoked_at = now
    db.flush()


# --- login throttling (in-process; documented, swap for Redis in multi-instance) ---
_failures: dict[str, list[float]] = {}
_lock = threading.Lock()


def login_rate_limited(key: str) -> bool:
    now = time.time()
    with _lock:
        lst = [t for t in _failures.get(key, []) if now - t < 300]
        _failures[key] = lst
        return len(lst) >= 8


def record_login_failure(key: str):
    with _lock:
        _failures.setdefault(key, []).append(time.time())


def clear_login_failures(key: str):
    with _lock:
        _failures.pop(key, None)


def _aware(dt):
    return dt


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    raw = request.cookies.get(COOKIE_NAME)
    via_bearer = False
    if not raw:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            raw = auth[7:].strip()
            via_bearer = True
    if not raw:
        raise HTTPException(401, detail={"code": "NOT_AUTHENTICATED", "message": "Login required"})
    # CSRF: cookie-authenticated mutating requests must carry a custom header a
    # cross-site form cannot set. Bearer-token clients are exempt.
    if not via_bearer and request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get("x-requested-with") != "XMLHttpRequest":
            raise HTTPException(403, detail={"code": "CSRF_CHECK_FAILED",
                                             "message": "Missing X-Requested-With header for cookie-authenticated request"})
    sess = db.scalar(select(DbSession).where(DbSession.token_hash == token_hash(raw)))
    if not sess or sess.revoked_at is not None:
        raise HTTPException(401, detail={"code": "SESSION_INVALID", "message": "Session invalid or logged out"})
    exp = sess.expires_at
    now = now_utc()
    # sqlite may return naive datetimes
    if exp.tzinfo is None:
        from datetime import timezone
        exp = exp.replace(tzinfo=timezone.utc)
    if exp <= now:
        raise HTTPException(401, detail={"code": "SESSION_EXPIRED", "message": "Session expired"})
    user = db.get(User, sess.user_id)
    if not user:
        raise HTTPException(401, detail={"code": "SESSION_INVALID", "message": "User not found"})
    request.state.session = sess
    return user


def require_role(*roles):
    def dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, detail={"code": "FORBIDDEN", "message": f"Requires role {roles}"})
        return user
    return dep


def err(code: str, message: str, status: int):
    raise HTTPException(status, detail={"code": code, "message": message})
