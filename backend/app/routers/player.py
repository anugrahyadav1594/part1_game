from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..db import get_db
from ..models import User, Transaction, Stock, HeatStockPrice, PENDING_STATUSES
from ..security import require_role
from ..events import EventCollector
from .. import services as svc

router = APIRouter(prefix="/api/player", tags=["player"])


def stocks_payload(db: Session, heat):
    if heat is None:
        return []
    rows = db.execute(select(Stock, HeatStockPrice).join(
        HeatStockPrice, HeatStockPrice.stock_id == Stock.id).where(
        HeatStockPrice.heat_id == heat.id, Stock.status == "ACTIVE").order_by(Stock.symbol)).all()
    return [{"stock_id": s.id, "symbol": s.symbol, "name": s.name, "ltp": str(p.current_ltp),
             "reference_price": str(p.reference_price), "price_version": p.price_version} for s, p in rows]


@router.get("/profile")
async def profile(user: User = Depends(require_role("PLAYER")), db: Session = Depends(get_db)):
    heat = svc.current_heat(db)
    if heat is None:
        return {"id": user.id, "public_user_id": user.public_user_id, "name": user.name, "status": user.status,
                "heat": None, "available_cash": "0", "total_cash": "0", "reserved_cash": "0",
                "holdings": [], "total_market_value": "0", "net_worth": "0", "pnl": "-1000000.00"}
    v = svc.valuation(db, heat, user.id)
    return {"id": user.id, "public_user_id": user.public_user_id, "name": user.name, "status": user.status,
            "heat": {"id": heat.id, "heat_number": heat.heat_number, "status": heat.status}, **v}


@router.get("/portfolio")
def portfolio(user: User = Depends(require_role("PLAYER")), db: Session = Depends(get_db)):
    heat = svc.current_heat(db)
    if heat is None:
        return {"available_cash": "0", "holdings": [], "net_worth": "0", "pnl": "-1000000.00"}
    return svc.valuation(db, heat, user.id)


@router.get("/stocks")
def stocks(user: User = Depends(require_role("PLAYER")), db: Session = Depends(get_db)):
    return stocks_payload(db, svc.current_heat(db))


@router.get("/pending-confirmations")
async def pending(user: User = Depends(require_role("PLAYER")), db: Session = Depends(get_db)):
    collector = EventCollector()
    txs = db.scalars(select(Transaction).where(
        ((Transaction.buyer_id == user.id) | (Transaction.seller_id == user.id)),
        Transaction.status.in_(PENDING_STATUSES)).order_by(Transaction.sequence_number.asc())).all()
    out = []
    for tx in txs:
        if svc.expire_if_needed(db, tx, collector):
            continue
        p = svc.tx_payload(db, tx)
        p["my_role"] = "BUYER" if tx.buyer_id == user.id else "SELLER"
        p["i_confirmed"] = (tx.buyer_confirmed_at is not None) if tx.buyer_id == user.id else (tx.seller_confirmed_at is not None)
        out.append(p)
    db.commit()
    await collector.flush()
    return out


@router.post("/transactions/{tx_id}/confirm")
async def confirm(tx_id: int, user: User = Depends(require_role("PLAYER")), db: Session = Depends(get_db)):
    collector = EventCollector()
    try:
        tx = svc.confirm_or_reject(db, tx_id, user, "CONFIRMED", collector)
    except HTTPException:
        if collector.committed:
            await collector.flush()
        raise
    db.commit()
    await collector.flush()
    return svc.tx_payload(db, tx)


@router.post("/transactions/{tx_id}/reject")
async def reject(tx_id: int, user: User = Depends(require_role("PLAYER")), db: Session = Depends(get_db)):
    collector = EventCollector()
    try:
        tx = svc.confirm_or_reject(db, tx_id, user, "REJECTED", collector)
    except HTTPException:
        if collector.committed:
            await collector.flush()
        raise
    db.commit()
    await collector.flush()
    return svc.tx_payload(db, tx)


@router.get("/transactions")
def my_transactions(user: User = Depends(require_role("PLAYER")), db: Session = Depends(get_db)):
    txs = db.scalars(select(Transaction).where(
        ((Transaction.buyer_id == user.id) | (Transaction.seller_id == user.id)))
        .order_by(Transaction.sequence_number.desc()).limit(100)).all()
    return [svc.tx_payload(db, t) for t in txs]
