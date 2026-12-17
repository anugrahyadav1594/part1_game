from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from ..db import get_db
from ..models import (User, Stock, Heat, HeatStockPrice, Portfolio, Transaction, AdminAuditLog,
                      AdminReauthToken, Session as DbSession, TransactionLedger, PENDING_STATUSES, now_utc)
from ..schemas import (CreateNamedUser, PatchUser, ResetPassword, StockIn, ReauthIn, CashAdjustment,
                       HoldingAdjustment, LtpAdjustment, SensitiveOp)
from ..security import (require_role, hash_password, verify_password, revoke_user_sessions,
                        token_hash, err)
from ..events import EventCollector
from .. import services as svc
import secrets, json

router = APIRouter(prefix="/api/admin", tags=["admin"])
admin_only = require_role("ADMIN")


def _as_utc(dt):
    return svc.as_utc(dt)


# ---------------------------------------------------------------- re-authentication
@router.post("/reauth")
def reauth(req: ReauthIn, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    """Verify fresh admin credentials; issue a short-lived single-use token scoped to one operation."""
    target = db.scalar(select(User).where(User.email == req.email, User.role == "ADMIN"))
    if target is None or target.id != admin.id or not verify_password(req.password, target.password_hash):
        err("REAUTH_FAILED", "Admin email/password verification failed", 401)
    raw = secrets.token_urlsafe(32)
    db.add(AdminReauthToken(admin_id=admin.id, scope=req.scope, token_hash=token_hash(raw),
                            expires_at=now_utc() + timedelta(minutes=5)))
    db.commit()
    return {"reauth_token": raw, "scope": req.scope, "expires_in_seconds": 300}


def consume_reauth(db: Session, admin: User, token: str, scope: str):
    row = db.scalar(svc.locked(db, select(AdminReauthToken).where(AdminReauthToken.token_hash == token_hash(token or ""))))
    if row is None or row.admin_id != admin.id or row.scope != scope or row.used_at is not None \
            or _as_utc(row.expires_at) <= now_utc():
        err("REAUTH_REQUIRED", "A valid, unexpired, single-use re-authentication token scoped to this operation is required", 403)
    row.used_at = now_utc()
    db.flush()
    return row


def audit_payload(a: AdminAuditLog):
    def parse(v):
        try:
            return json.loads(v) if v else None
        except Exception:
            return v
    return {"id": a.id, "admin_id": a.admin_id, "admin_email": a.admin_email, "action_type": a.action_type,
            "entity_type": a.entity_type, "entity_id": a.entity_id, "previous_value": parse(a.previous_value),
            "new_value": parse(a.new_value), "reason": a.reason, "heat_id": a.heat_id,
            "transaction_id": a.transaction_id,
            "created_at": _as_utc(a.created_at).isoformat() if a.created_at else None}


# ---------------------------------------------------------------- overview / competition
@router.get("/overview")
def overview(admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    heat = svc.current_heat(db)
    comp = svc.ensure_competition(db)
    db.commit()
    return {"competition": {"id": comp.id, "name": comp.name},
            "current_heat": {"id": heat.id, "heat_number": heat.heat_number, "status": heat.status} if heat else None,
            "players": db.scalar(select(func.count(User.id)).where(User.role == "PLAYER")),
            "dmats": db.scalar(select(func.count(User.id)).where(User.role == "DMAT")),
            "stocks": db.scalar(select(func.count(Stock.id)).where(Stock.status == "ACTIVE")),
            "pending_transactions": db.scalar(select(func.count(Transaction.id)).where(Transaction.status.in_(PENDING_STATUSES)))}


# ---------------------------------------------------------------- players
def player_row(db, u: User, heat):
    if heat is not None:
        v = svc.valuation(db, heat, u.id)
        return {"id": u.id, "public_user_id": u.public_user_id, "name": u.name, "status": u.status,
                "available_cash": v["available_cash"], "total_cash": v["total_cash"], "reserved_cash": v["reserved_cash"],
                "net_worth": v["net_worth"], "pnl": v["pnl"], "has_portfolio": True}
    return {"id": u.id, "public_user_id": u.public_user_id, "name": u.name, "status": u.status,
            "available_cash": "0", "total_cash": "0", "reserved_cash": "0", "net_worth": "0",
            "pnl": "-1000000.00", "has_portfolio": False}


@router.get("/players")
def list_players(q: str | None = None, status: str | None = None, page: int = Query(1, ge=1),
                 limit: int = Query(50, ge=1, le=200), admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    heat = svc.current_heat(db)
    stmt = select(User).where(User.role == "PLAYER")
    if q:
        stmt = stmt.where((User.name.ilike(f"%{q}%")) | (User.public_user_id.ilike(f"%{q}%")))
    if status:
        stmt = stmt.where(User.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    users = db.scalars(stmt.order_by(User.public_user_id).offset((page - 1) * limit).limit(limit)).all()
    return {"items": [player_row(db, u, heat) for u in users], "total": total, "page": page, "limit": limit}


@router.post("/players")
def create_player(req: CreateNamedUser, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    seq = svc.next_counter(db, "player")
    u = User(public_user_id=f"P{seq:04d}", name=req.name, password_hash=hash_password(req.password),
             role="PLAYER", status="ACTIVE")
    db.add(u)
    db.flush()
    heat = svc.get_latest_heat(db)
    allocated = False
    if heat is not None and heat.status != "COMPLETED":
        allocated = svc.allocate_player_to_heat(db, heat, u)
    svc.write_audit(db, admin, "PLAYER_CREATED", "player", u.public_user_id,
                    new={"name": u.name, "allocated_to_heat": heat.id if allocated else None},
                    heat_id=heat.id if allocated else None)
    db.commit()
    return player_row(db, u, svc.current_heat(db))


@router.get("/players/{player_id}")
def get_player(player_id: int, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    u = db.get(User, player_id)
    if u is None or u.role != "PLAYER":
        err("PLAYER_NOT_FOUND", "Player not found", 404)
    heat = svc.current_heat(db)
    row = player_row(db, u, heat)
    row["portfolio"] = svc.valuation(db, heat, u.id) if heat else None
    row["sessions"] = [{"id": s.id, "created_at": _as_utc(s.created_at).isoformat() if s.created_at else None,
                        "expires_at": _as_utc(s.expires_at).isoformat() if s.expires_at else None,
                        "revoked_at": _as_utc(s.revoked_at).isoformat() if s.revoked_at else None,
                        "device_identifier": s.device_identifier}
                       for s in db.scalars(select(DbSession).where(DbSession.user_id == u.id).order_by(DbSession.id.desc()).limit(5))]
    return row


@router.patch("/players/{player_id}")
def patch_player(player_id: int, req: PatchUser, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    u = db.get(User, player_id)
    if u is None or u.role != "PLAYER":
        err("PLAYER_NOT_FOUND", "Player not found", 404)
    if req.status and req.status != u.status:
        err("USE_FREEZE_ENDPOINT", "Use the freeze/unfreeze endpoints for account status changes", 400)
    if req.name:
        u.name = req.name
    db.commit()
    return player_row(db, u, svc.current_heat(db))


@router.post("/players/{player_id}/freeze")
async def freeze_player(player_id: int, req: SensitiveOp, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    consume_reauth(db, admin, req.reauth_token, f"freeze:{player_id}")
    u = db.get(User, player_id)
    if u is None or u.role != "PLAYER":
        err("PLAYER_NOT_FOUND", "Player not found", 404)
    collector = EventCollector()
    svc.cancel_pending_for_player(db, u.id, collector)
    prev = u.status
    u.status = "FROZEN"
    revoke_user_sessions(db, u.id)
    heat = svc.current_heat(db)
    svc.write_audit(db, admin, "PLAYER_FROZEN", "player", u.public_user_id, previous=prev, new="FROZEN",
                    reason=req.reason, heat_id=heat.id if heat else None)
    db.commit()
    collector.emit("PLAYER_STATUS_UPDATED", {"player_id": u.id, "public_user_id": u.public_user_id, "status": "FROZEN"})
    await collector.flush()
    return player_row(db, u, svc.current_heat(db))


@router.post("/players/{player_id}/unfreeze")
async def unfreeze_player(player_id: int, req: SensitiveOp, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    consume_reauth(db, admin, req.reauth_token, f"unfreeze:{player_id}")
    u = db.get(User, player_id)
    if u is None or u.role != "PLAYER":
        err("PLAYER_NOT_FOUND", "Player not found", 404)
    prev = u.status
    u.status = "ACTIVE"
    heat = svc.current_heat(db)
    svc.write_audit(db, admin, "PLAYER_UNFROZEN", "player", u.public_user_id, previous=prev, new="ACTIVE",
                    reason=req.reason, heat_id=heat.id if heat else None)
    db.commit()
    collector = EventCollector()
    collector.emit("PLAYER_STATUS_UPDATED", {"player_id": u.id, "public_user_id": u.public_user_id, "status": "ACTIVE"})
    await collector.flush()
    return player_row(db, u, svc.current_heat(db))


@router.post("/players/{player_id}/reset-password")
def reset_player_password(player_id: int, req: ResetPassword, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    consume_reauth(db, admin, req.reauth_token, f"password_reset_player:{player_id}")
    u = db.get(User, player_id)
    if u is None or u.role != "PLAYER":
        err("PLAYER_NOT_FOUND", "Player not found", 404)
    u.password_hash = hash_password(req.new_password)
    revoke_user_sessions(db, u.id)
    svc.write_audit(db, admin, "PLAYER_PASSWORD_RESET", "player", u.public_user_id, new="password reset (sessions revoked)")
    db.commit()
    return {"ok": True}


@router.post("/players/{player_id}/terminate-session")
async def terminate_session(player_id: int, req: SensitiveOp, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    consume_reauth(db, admin, req.reauth_token, f"terminate_session:{player_id}")
    u = db.get(User, player_id)
    if u is None or u.role != "PLAYER":
        err("PLAYER_NOT_FOUND", "Player not found", 404)
    revoke_user_sessions(db, u.id)
    svc.write_audit(db, admin, "PLAYER_SESSION_TERMINATED", "player", u.public_user_id, new="all sessions revoked", reason=req.reason)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- DMATs
@router.get("/dmats")
def list_dmats(admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    rows = db.scalars(select(User).where(User.role == "DMAT").order_by(User.public_user_id)).all()
    return [{"id": u.id, "public_user_id": u.public_user_id, "name": u.name, "status": u.status,
             "email": u.email, "created_at": _as_utc(u.created_at).isoformat() if u.created_at else None} for u in rows]


@router.post("/dmats")
def create_dmat(req: CreateNamedUser, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    seq = svc.next_counter(db, "dmat")
    u = User(public_user_id=f"D{seq:04d}", name=req.name, password_hash=hash_password(req.password),
             role="DMAT", status="ACTIVE")
    db.add(u)
    db.flush()
    svc.write_audit(db, admin, "DMAT_CREATED", "dmat", u.public_user_id, new={"name": u.name})
    db.commit()
    return {"id": u.id, "public_user_id": u.public_user_id, "name": u.name, "status": u.status}


@router.patch("/dmats/{dmat_id}")
def patch_dmat(dmat_id: int, req: PatchUser, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    u = db.get(User, dmat_id)
    if u is None or u.role != "DMAT":
        err("DMAT_NOT_FOUND", "DMAT not found", 404)
    if req.status and req.status != u.status:
        err("USE_DMAT_STATUS_ENDPOINT", "Use activate/deactivate endpoints (they require re-authentication)", 400)
    if req.name:
        u.name = req.name
    db.commit()
    return {"id": u.id, "public_user_id": u.public_user_id, "name": u.name, "status": u.status}


@router.post("/dmats/{dmat_id}/activate")
async def activate_dmat(dmat_id: int, req: SensitiveOp, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    consume_reauth(db, admin, req.reauth_token, f"dmat_status:{dmat_id}")
    u = db.get(User, dmat_id)
    if u is None or u.role != "DMAT":
        err("DMAT_NOT_FOUND", "DMAT not found", 404)
    prev = u.status
    u.status = "ACTIVE"
    svc.write_audit(db, admin, "DMAT_ACTIVATED", "dmat", u.public_user_id, previous=prev, new="ACTIVE", reason=req.reason)
    db.commit()
    collector = EventCollector()
    collector.emit("PLAYER_STATUS_UPDATED", {"user_id": u.id, "public_user_id": u.public_user_id, "status": "ACTIVE", "role": "DMAT"})
    await collector.flush()
    return {"id": u.id, "public_user_id": u.public_user_id, "name": u.name, "status": u.status}


@router.post("/dmats/{dmat_id}/deactivate")
async def deactivate_dmat(dmat_id: int, req: SensitiveOp, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    consume_reauth(db, admin, req.reauth_token, f"dmat_status:{dmat_id}")
    u = db.get(User, dmat_id)
    if u is None or u.role != "DMAT":
        err("DMAT_NOT_FOUND", "DMAT not found", 404)
    prev = u.status
    u.status = "INACTIVE"
    revoke_user_sessions(db, u.id)
    svc.write_audit(db, admin, "DMAT_DEACTIVATED", "dmat", u.public_user_id, previous=prev, new="INACTIVE", reason=req.reason)
    db.commit()
    collector = EventCollector()
    collector.emit("PLAYER_STATUS_UPDATED", {"user_id": u.id, "public_user_id": u.public_user_id, "status": "INACTIVE", "role": "DMAT"})
    await collector.flush()
    return {"id": u.id, "public_user_id": u.public_user_id, "name": u.name, "status": u.status}


@router.post("/dmats/{dmat_id}/reset-password")
def reset_dmat_password(dmat_id: int, req: ResetPassword, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    consume_reauth(db, admin, req.reauth_token, f"password_reset_dmat:{dmat_id}")
    u = db.get(User, dmat_id)
    if u is None or u.role != "DMAT":
        err("DMAT_NOT_FOUND", "DMAT not found", 404)
    u.password_hash = hash_password(req.new_password)
    revoke_user_sessions(db, u.id)
    svc.write_audit(db, admin, "DMAT_PASSWORD_RESET", "dmat", u.public_user_id, new="password reset (sessions revoked)")
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- stocks
def _stock_universe_locked(db) -> bool:
    """Once any heat has started, the stock universe is fixed across heats."""
    return db.scalar(select(func.count(Heat.id)).where(Heat.started_at.isnot(None))) > 0


@router.get("/stocks")
def list_stocks(admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    heat = svc.current_heat(db)
    rows = db.scalars(select(Stock).order_by(Stock.symbol)).all()
    out = []
    for s in rows:
        price = db.scalar(select(HeatStockPrice).where(HeatStockPrice.heat_id == heat.id, HeatStockPrice.stock_id == s.id)) if heat else None
        out.append({"id": s.id, "symbol": s.symbol, "name": s.name, "status": s.status,
                    "reference_price": str(s.reference_price),
                    "current_ltp": str(price.current_ltp) if price else None,
                    "price_version": price.price_version if price else None})
    return out


@router.post("/stocks")
def create_stock(req: StockIn, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    if _stock_universe_locked(db):
        err("STOCK_UNIVERSE_FIXED", "Stocks cannot be added once a competition heat has started", 409)
    if db.scalar(select(Stock).where(Stock.symbol == req.symbol.upper())):
        err("DUPLICATE_SYMBOL", "A stock with this symbol already exists", 409)
    s = Stock(symbol=req.symbol.upper(), name=req.name, reference_price=Decimal("1000"), status=req.status)
    db.add(s)
    db.flush()
    for heat in db.scalars(select(Heat)).all():
        svc.ensure_heat_price(db, heat, s)
    svc.write_audit(db, admin, "STOCK_CREATED", "stock", s.symbol, new={"name": s.name, "status": s.status})
    db.commit()
    return {"id": s.id, "symbol": s.symbol, "name": s.name, "status": s.status, "reference_price": "1000"}


@router.patch("/stocks/{stock_id}")
def patch_stock(stock_id: int, req: StockIn, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    if _stock_universe_locked(db):
        err("STOCK_UNIVERSE_FIXED", "Stock configuration is fixed once a heat has started", 409)
    s = db.get(Stock, stock_id)
    if s is None:
        err("STOCK_NOT_FOUND", "Stock not found", 404)
    s.symbol = req.symbol.upper()
    s.name = req.name
    s.status = req.status
    db.commit()
    return {"id": s.id, "symbol": s.symbol, "name": s.name, "status": s.status}


# ---------------------------------------------------------------- leaderboard / transactions / audit
@router.get("/leaderboard")
def get_leaderboard(heat_id: int | None = None, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    heat = db.get(Heat, heat_id) if heat_id else svc.current_heat(db)
    if heat is None:
        return {"heat": None, "rankings": []}
    return {"heat": {"id": heat.id, "heat_number": heat.heat_number, "status": heat.status},
            "rankings": svc.leaderboard(db, heat)}


@router.get("/transactions")
async def list_transactions(public_transaction_id: str | None = None, buyer_id: str | None = None,
                            seller_id: str | None = None, dmat_id: str | None = None,
                            stock_id: int | None = None, status: str | None = None, heat_id: int | None = None,
                            date_from: datetime | None = None, date_to: datetime | None = None,
                            page: int = Query(1, ge=1), limit: int = Query(50, ge=1, le=200),
                            admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    collector = EventCollector()
    svc.sweep_expired(db, collector)
    stmt = select(Transaction)
    if public_transaction_id:
        stmt = stmt.where(Transaction.public_transaction_id.ilike(f"%{public_transaction_id}%"))
    for filt, role in ((buyer_id, "PLAYER"), (seller_id, "PLAYER"), (dmat_id, "DMAT")):
        if filt:
            u = svc.resolve_user(db, filt, role)
            if u is None:
                return {"items": [], "total": 0, "page": page, "limit": limit}
            col = Transaction.buyer_id if filt is buyer_id else Transaction.seller_id if filt is seller_id else Transaction.dmat_id
            stmt = stmt.where(col == u.id)
    if stock_id:
        stmt = stmt.where(Transaction.stock_id == stock_id)
    if status:
        stmt = stmt.where(Transaction.status == status)
    if heat_id:
        stmt = stmt.where(Transaction.heat_id == heat_id)
    if date_from:
        stmt = stmt.where(Transaction.created_at >= date_from)
    if date_to:
        stmt = stmt.where(Transaction.created_at <= date_to)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    txs = db.scalars(stmt.order_by(Transaction.sequence_number.desc()).offset((page - 1) * limit).limit(limit)).all()
    items = [svc.tx_payload(db, t) for t in txs]
    db.commit()
    await collector.flush()
    return {"items": items, "total": total, "page": page, "limit": limit}


@router.get("/audit-logs")
def list_audit(action_type: str | None = None, entity_id: str | None = None,
               page: int = Query(1, ge=1), limit: int = Query(50, ge=1, le=200),
               admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    stmt = select(AdminAuditLog)
    if action_type:
        stmt = stmt.where(AdminAuditLog.action_type == action_type)
    if entity_id:
        stmt = stmt.where(AdminAuditLog.entity_id == entity_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(AdminAuditLog.id.desc()).offset((page - 1) * limit).limit(limit)).all()
    return {"items": [audit_payload(a) for a in rows], "total": total, "page": page, "limit": limit}


# ---------------------------------------------------------------- adjustments
def _adjustable_heat(db) -> Heat:
    heat = svc.current_heat(db)
    if heat is None:
        err("NO_HEAT", "No heat exists; initialize a heat first", 409)
    if heat.status == "COMPLETED":
        err("HEAT_COMPLETED", "Latest heat is COMPLETED; adjustments apply to a NOT_STARTED/ACTIVE heat only", 409)
    return heat


@router.post("/adjustments/cash")
async def adjust_cash(req: CashAdjustment, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    consume_reauth(db, admin, req.reauth_token, f"cash:{req.player_id}")
    player = db.get(User, req.player_id)
    if player is None or player.role != "PLAYER":
        err("PLAYER_NOT_FOUND", "Player not found", 404)
    heat = _adjustable_heat(db)
    pf = svc.get_portfolio(db, heat.id, player.id)
    if pf is None:
        err("PORTFOLIO_NOT_FOUND", "Player has no portfolio in the current heat", 404)
    prev = pf.total_cash
    if req.new_total_cash is not None:
        new = svc.q2(req.new_total_cash)
    elif req.delta is not None:
        new = svc.q2(prev + req.delta)
    else:
        err("AMOUNT_REQUIRED", "Provide new_total_cash or delta", 400)
    if new < 0 or new < pf.reserved_cash:
        err("ADJUSTMENT_WOULD_BREACH_RESERVATIONS",
            "New total cash cannot be negative or below currently reserved cash; reject/cancel pending transactions first", 409)
    pf.total_cash = new
    db.add(TransactionLedger(heat_id=heat.id, player_id=player.id, entry_type="ADMIN_CASH_ADJUSTMENT",
                             cash_delta=svc.q2(new - prev)))
    db.flush()
    svc.record_snapshot(db, heat, player.id, "ADMIN_CASH_ADJUSTMENT", f"audit:cash:{player.public_user_id}")
    svc.write_audit(db, admin, "CASH_ADJUSTED", "player", player.public_user_id,
                    previous={"total_cash": str(prev)}, new={"total_cash": str(new), "delta": str(svc.q2(new - prev))},
                    reason=req.reason, heat_id=heat.id)
    db.commit()
    collector = EventCollector()
    collector.emit("CASH_BALANCE_UPDATED", {"heat_id": heat.id, "player_id": player.id}, user_ids=[player.id])
    collector.emit("PORTFOLIO_UPDATED", {"heat_id": heat.id, "player_id": player.id}, user_ids=[player.id])
    collector.emit("LEADERBOARD_UPDATED", {"heat_id": heat.id})
    await collector.flush()
    return svc.valuation(db, heat, player.id)


@router.post("/adjustments/holdings")
async def adjust_holdings(req: HoldingAdjustment, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    consume_reauth(db, admin, req.reauth_token, f"holdings:{req.player_id}:{req.stock_id}")
    player = db.get(User, req.player_id)
    if player is None or player.role != "PLAYER":
        err("PLAYER_NOT_FOUND", "Player not found", 404)
    stock = db.get(Stock, req.stock_id)
    if stock is None:
        err("STOCK_NOT_FOUND", "Stock not found", 404)
    heat = _adjustable_heat(db)
    svc.ensure_heat_price(db, heat, stock)
    h = svc.get_holding(db, heat.id, player.id, stock.id)
    if h is None:
        h = PortfolioHolding(heat_id=heat.id, player_id=player.id, stock_id=stock.id, total_quantity=0, reserved_quantity=0)
        db.add(h)
        db.flush()
    prev = h.total_quantity
    if req.new_total_quantity is not None:
        new = req.new_total_quantity
    elif req.delta is not None:
        new = prev + req.delta
    else:
        err("AMOUNT_REQUIRED", "Provide new_total_quantity or delta", 400)
    if new < 0 or new < h.reserved_quantity:
        err("ADJUSTMENT_WOULD_BREACH_RESERVATIONS",
            "New quantity cannot be negative or below currently reserved shares", 409)
    h.total_quantity = new
    db.add(TransactionLedger(heat_id=heat.id, player_id=player.id, entry_type="ADMIN_HOLDING_ADJUSTMENT",
                             stock_id=stock.id, quantity_delta=new - prev))
    db.flush()
    svc.record_snapshot(db, heat, player.id, "ADMIN_HOLDING_ADJUSTMENT", f"audit:holdings:{player.public_user_id}:{stock.symbol}")
    svc.write_audit(db, admin, "HOLDINGS_ADJUSTED", "player", player.public_user_id,
                    previous={"stock": stock.symbol, "quantity": prev},
                    new={"stock": stock.symbol, "quantity": new, "delta": new - prev},
                    reason=req.reason, heat_id=heat.id)
    db.commit()
    collector = EventCollector()
    collector.emit("PORTFOLIO_UPDATED", {"heat_id": heat.id, "player_id": player.id}, user_ids=[player.id])
    collector.emit("LEADERBOARD_UPDATED", {"heat_id": heat.id})
    await collector.flush()
    return svc.valuation(db, heat, player.id)


@router.post("/adjustments/ltp")
async def adjust_ltp(req: LtpAdjustment, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    consume_reauth(db, admin, req.reauth_token, f"ltp:{req.stock_id}")
    stock = db.get(Stock, req.stock_id)
    if stock is None:
        err("STOCK_NOT_FOUND", "Stock not found", 404)
    if req.new_ltp <= 0:
        err("INVALID_LTP", "New LTP must be greater than zero", 400)
    heat = _adjustable_heat(db)
    price = svc.ensure_heat_price(db, heat, stock)
    prev = price.current_ltp
    collector = EventCollector()
    # Pending requests were captured against the old price version: invalidate them safely.
    pend = db.scalars(select(Transaction).where(Transaction.heat_id == heat.id, Transaction.stock_id == stock.id,
                                                Transaction.status.in_(PENDING_STATUSES))).all()
    for tx in pend:
        svc.invalidate_tx(db, tx, collector)
    new = svc.q2(req.new_ltp)
    price.current_ltp = new
    price.price_version += 1
    price.updated_at = now_utc()
    db.flush()
    svc.snapshot_stock_holders(db, heat, stock.id, "ADMIN_LTP_ADJUSTMENT", f"audit:ltp:{stock.symbol}")
    svc.write_audit(db, admin, "LTP_ADJUSTED", "stock", stock.symbol,
                    previous={"ltp": str(prev)}, new={"ltp": str(new)}, reason=req.reason, heat_id=heat.id)
    db.commit()
    collector.emit("STOCK_LTP_UPDATED", {"stock_id": stock.id, "heat_id": heat.id, "ltp": str(new),
                                         "previous_ltp": str(prev), "price_version": price.price_version})
    collector.emit("LEADERBOARD_UPDATED", {"heat_id": heat.id})
    await collector.flush()
    return {"stock_id": stock.id, "symbol": stock.symbol, "previous_ltp": str(prev), "ltp": str(new),
            "price_version": price.price_version}


# ---------------------------------------------------------------- heats
from pydantic import BaseModel as _BM


class HeatAction(_BM):
    reason: str | None = None


def heat_payload(db, h: Heat):
    return {"id": h.id, "heat_number": h.heat_number, "status": h.status, "competition_id": h.competition_id,
            "started_at": _as_utc(h.started_at).isoformat() if h.started_at else None,
            "ended_at": _as_utc(h.ended_at).isoformat() if h.ended_at else None,
            "created_at": _as_utc(h.created_at).isoformat() if h.created_at else None,
            "players_allocated": db.scalar(select(func.count(Portfolio.id)).where(Portfolio.heat_id == h.id)),
            "transactions": db.scalar(select(func.count(Transaction.id)).where(Transaction.heat_id == h.id))}


@router.get("/heats")
def list_heats(admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    heats = db.scalars(select(Heat).order_by(Heat.heat_number)).all()
    return [heat_payload(db, h) for h in heats]


@router.post("/heats")
async def create_heat(payload: HeatAction | None = None, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    if svc.get_active_heat(db) is not None:
        err("ANOTHER_HEAT_ACTIVE", "Stop the ACTIVE heat before initializing a new heat", 409)
    heat = svc.create_and_initialize_heat(db, admin, reason=payload.reason if payload else None)
    db.commit()
    collector = EventCollector()
    collector.emit("COMPETITION_STATUS_UPDATED", {"heat_id": heat.id, "heat_number": heat.heat_number, "status": heat.status})
    collector.emit("LEADERBOARD_UPDATED", {"heat_id": heat.id})
    await collector.flush()
    return heat_payload(db, heat)


@router.post("/heats/{heat_id}/initialize")
def initialize_heat(heat_id: int, payload: HeatAction | None = None, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    heat = db.get(Heat, heat_id)
    if heat is None:
        err("HEAT_NOT_FOUND", "Heat not found", 404)
    if heat.status == "COMPLETED":
        err("HEAT_COMPLETED", "A completed heat cannot be re-initialized", 409)
    svc.initialize_heat(db, heat)
    svc.write_audit(db, admin, "HEAT_INITIALIZED", "heat", heat.id, new={"status": heat.status},
                    reason=payload.reason if payload else None, heat_id=heat.id)
    db.commit()
    return heat_payload(db, heat)


@router.post("/heats/{heat_id}/start")
async def start_heat(heat_id: int, payload: HeatAction | None = None, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    heat = db.get(Heat, heat_id)
    if heat is None:
        err("HEAT_NOT_FOUND", "Heat not found", 404)
    collector = EventCollector()
    svc.start_heat(db, heat, admin, collector, reason=payload.reason if payload else None)
    db.commit()
    await collector.flush()
    return heat_payload(db, heat)


@router.post("/heats/{heat_id}/stop")
async def stop_heat(heat_id: int, payload: HeatAction | None = None, admin: User = Depends(admin_only), db: Session = Depends(get_db)):
    heat = db.get(Heat, heat_id)
    if heat is None:
        err("HEAT_NOT_FOUND", "Heat not found", 404)
    collector = EventCollector()
    svc.stop_heat(db, heat, admin, collector, reason=payload.reason if payload else None)
    db.commit()
    await collector.flush()
    return heat_payload(db, heat)
