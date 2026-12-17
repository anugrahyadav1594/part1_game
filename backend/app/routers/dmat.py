from fastapi import APIRouter, Depends, Header
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..db import get_db
from ..models import User, Transaction, PENDING_STATUSES
from ..schemas import TransactionIn, ValidateIn
from ..security import require_role, err
from ..events import EventCollector
from .. import services as svc
from .player import stocks_payload

router = APIRouter(prefix="/api/dmat", tags=["dmat"])


@router.get("/stocks")
def stocks(user: User = Depends(require_role("DMAT")), db: Session = Depends(get_db)):
    return stocks_payload(db, svc.current_heat(db))


@router.get("/me")
def me(user: User = Depends(require_role("DMAT"))):
    return {"id": user.id, "public_user_id": user.public_user_id, "name": user.name, "status": user.status}


@router.post("/transactions/validate")
def validate(req: ValidateIn, user: User = Depends(require_role("DMAT")), db: Session = Depends(get_db)):
    res = svc.validate_transaction(db, user, req.buyer_id, req.seller_id, req.stock_id, req.quantity, req.execution_price)
    return {k: v for k, v in res.items() if not k.startswith("_")}


@router.post("/transactions")
async def create(req: TransactionIn, user: User = Depends(require_role("DMAT")),
                 idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
                 db: Session = Depends(get_db)):
    collector = EventCollector()
    tx = svc.create_transaction(db, user, req.buyer_id, req.seller_id, req.stock_id, req.quantity,
                                req.execution_price, req.idempotency_key or idempotency_key_header, collector)
    db.commit()
    await collector.flush()
    return svc.tx_payload(db, tx)


@router.get("/transactions")
async def mine(user: User = Depends(require_role("DMAT")), db: Session = Depends(get_db)):
    collector = EventCollector()
    txs = db.scalars(select(Transaction).where(Transaction.dmat_id == user.id)
                     .order_by(Transaction.sequence_number.desc()).limit(100)).all()
    out = []
    for tx in txs:
        svc.expire_if_needed(db, tx, collector)
        out.append(svc.tx_payload(db, tx))
    db.commit()
    await collector.flush()
    return out


@router.post("/transactions/{tx_id}/cancel")
async def cancel(tx_id: int, user: User = Depends(require_role("DMAT")), db: Session = Depends(get_db)):
    collector = EventCollector()
    tx = db.get(Transaction, tx_id)
    if tx is None:
        err("TRANSACTION_NOT_FOUND", "Transaction not found", 404)
    if tx.dmat_id != user.id:
        err("NOT_OWNER", "A DMAT can only cancel their own pending transactions", 403)
    if svc.expire_if_needed(db, tx, collector):
        db.commit()
        await collector.flush()
        err("TRANSACTION_EXPIRED", "Transaction already expired", 409)
    if tx.status not in PENDING_STATUSES:
        err("TRANSACTION_NOT_PENDING", f"Transaction is {tx.status}", 409)
    svc.terminate_pending(db, tx, "CANCELLED", collector, "TRANSACTION_CANCELLED")
    svc.try_execute_blocked(db, tx.heat_id, tx.stock_id, collector)
    db.commit()
    await collector.flush()
    return svc.tx_payload(db, tx)
