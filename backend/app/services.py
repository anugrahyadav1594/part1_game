"""Financial calculation + transaction engine.

Lock ordering (consistent everywhere to avoid deadlocks):
  heat -> heat_stock_price -> portfolios (by player_id) -> holdings (by player_id, stock_id) -> transaction
All money is Decimal. SQLite (dev) serializes writers; PostgreSQL uses
SELECT ... FOR UPDATE via `locked()`.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from .models import (User, Competition, Heat, Stock, HeatStockPrice, Portfolio, PortfolioHolding,
                     Transaction, TransactionReservation, TransactionLedger, AdminAuditLog,
                     LeaderboardSnapshot, PlayerConfirmationEvent, Counter, PENDING_STATUSES, now_utc)
from .security import err
from .config import TX_TTL_SECONDS, COMPETITION_NAME

INITIAL_CASH = Decimal("500000")
INITIAL_QTY = 100
INITIAL_LTP = Decimal("1000")
INITIAL_NET_WORTH = Decimal("1000000")
CENT = Decimal("0.01")


def q2(x) -> Decimal:
    return Decimal(str(x)).quantize(CENT)


def as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def locked(db: Session, stmt):
    if db.bind and db.bind.dialect.name != "sqlite":
        stmt = stmt.with_for_update()
    return stmt


def next_counter(db: Session, name: str) -> int:
    row = db.scalar(locked(db, select(Counter).where(Counter.name == name)))
    if row is None:
        row = Counter(name=name, value=0)
        db.add(row)
        db.flush()
    row.value += 1
    db.flush()
    return row.value


def ensure_competition(db: Session) -> Competition:
    comp = db.scalar(select(Competition).limit(1))
    if comp is None:
        comp = Competition(name=COMPETITION_NAME)
        db.add(comp)
        db.flush()
    return comp


def get_latest_heat(db: Session) -> Heat | None:
    return db.scalar(select(Heat).order_by(Heat.heat_number.desc()).limit(1))


def get_active_heat(db: Session) -> Heat | None:
    return db.scalar(select(Heat).where(Heat.status == "ACTIVE").order_by(Heat.heat_number.desc()).limit(1))


def current_heat(db: Session) -> Heat | None:
    """Heat used for display/valuation: active if any, else latest."""
    return get_active_heat(db) or get_latest_heat(db)


def ensure_heat_price(db: Session, heat: Heat, stock: Stock) -> HeatStockPrice:
    row = db.scalar(select(HeatStockPrice).where(HeatStockPrice.heat_id == heat.id, HeatStockPrice.stock_id == stock.id))
    if row is None:
        row = HeatStockPrice(heat_id=heat.id, stock_id=stock.id, reference_price=INITIAL_LTP,
                             current_ltp=INITIAL_LTP, price_version=0)
        db.add(row)
        db.flush()
    return row


def resolve_user(db: Session, identifier, role: str | None = None) -> User | None:
    if identifier is None:
        return None
    s = str(identifier).strip()
    u = db.scalar(select(User).where(User.public_user_id == s))
    if u is None and s.isdigit():
        u = db.get(User, int(s))
    if u is not None and role and u.role != role:
        return None
    return u


# ---------------------------------------------------------------- valuation
def get_portfolio(db: Session, heat_id: int, player_id: int) -> Portfolio | None:
    return db.scalar(select(Portfolio).where(Portfolio.heat_id == heat_id, Portfolio.player_id == player_id))


def get_holding(db: Session, heat_id: int, player_id: int, stock_id: int) -> PortfolioHolding | None:
    return db.scalar(select(PortfolioHolding).where(PortfolioHolding.heat_id == heat_id,
                                                     PortfolioHolding.player_id == player_id,
                                                     PortfolioHolding.stock_id == stock_id))


def valuation(db: Session, heat: Heat, player_id: int) -> dict:
    pf = get_portfolio(db, heat.id, player_id)
    total_cash = pf.total_cash if pf else Decimal("0")
    reserved_cash = pf.reserved_cash if pf else Decimal("0")
    holdings = db.scalars(select(PortfolioHolding).where(PortfolioHolding.heat_id == heat.id,
                                                          PortfolioHolding.player_id == player_id)).all()
    rows, market_value = [], Decimal("0")
    for h in holdings:
        price = db.scalar(select(HeatStockPrice).where(HeatStockPrice.heat_id == heat.id, HeatStockPrice.stock_id == h.stock_id))
        ltp = price.current_ltp if price else INITIAL_LTP
        mv = q2(Decimal(h.total_quantity) * ltp)
        market_value += mv
        stock = db.get(Stock, h.stock_id)
        rows.append({"stock_id": h.stock_id, "symbol": stock.symbol if stock else None,
                     "name": stock.name if stock else None, "quantity": h.total_quantity,
                     "reserved_quantity": h.reserved_quantity,
                     "available_quantity": h.total_quantity - h.reserved_quantity,
                     "ltp": str(ltp), "market_value": str(mv)})
    rows.sort(key=lambda r: r["symbol"] or "")
    net_worth = q2(total_cash + market_value)
    return {"heat_id": heat.id, "player_id": player_id, "total_cash": str(total_cash),
            "reserved_cash": str(reserved_cash), "available_cash": str(q2(total_cash - reserved_cash)),
            "holdings": rows, "total_market_value": str(q2(market_value)),
            "net_worth": str(net_worth), "pnl": str(q2(net_worth - INITIAL_NET_WORTH))}


def record_snapshot(db: Session, heat: Heat, player_id: int, event_type: str, event_id: str | None = None):
    if get_portfolio(db, heat.id, player_id) is None:
        return
    v = valuation(db, heat, player_id)
    db.add(LeaderboardSnapshot(heat_id=heat.id, player_id=player_id, net_worth=Decimal(v["net_worth"]),
                               event_type=event_type, event_id=event_id))
    db.flush()


def snapshot_stock_holders(db: Session, heat, stock_id: int, event_type: str, event_id: str | None = None):
    heat_id = heat if isinstance(heat, int) else heat.id
    heat_obj = db.get(Heat, heat_id) if isinstance(heat, int) else heat
    player_ids = db.scalars(select(PortfolioHolding.player_id).where(
        PortfolioHolding.heat_id == heat_id, PortfolioHolding.stock_id == stock_id)).all()
    for pid in sorted(set(player_ids)):
        record_snapshot(db, heat_obj, pid, event_type, event_id)


def leaderboard(db: Session, heat: Heat) -> list[dict]:
    players = db.scalars(select(User).where(User.role == "PLAYER")).all()
    out = []
    for p in players:
        if get_portfolio(db, heat.id, p.id) is None:
            continue
        v = valuation(db, heat, p.id)
        nw = Decimal(v["net_worth"])
        # earliest time this exact net worth was attained (tie-breaker)
        snaps = db.scalars(select(LeaderboardSnapshot).where(
            LeaderboardSnapshot.heat_id == heat.id, LeaderboardSnapshot.player_id == p.id,
            LeaderboardSnapshot.net_worth == nw)).all()
        earliest = min((as_utc(s.recorded_at) for s in snaps), default=None)
        pf = get_portfolio(db, heat.id, p.id)
        out.append({"rank": 0, "player_id": p.id, "public_user_id": p.public_user_id, "name": p.name,
                    "status": p.status, "available_cash": v["available_cash"], "total_cash": v["total_cash"],
                    "reserved_cash": v["reserved_cash"], "net_worth": v["net_worth"], "pnl": v["pnl"],
                    "_nw": nw, "_earliest": earliest, "_pf_created": as_utc(pf.created_at) if pf else None})
    out.sort(key=lambda r: (-r["_nw"], r["_earliest"] or r["_pf_created"], r["public_user_id"]))
    for i, r in enumerate(out, 1):
        r["rank"] = i
        r["attained_at"] = (r["_earliest"] or r["_pf_created"]).isoformat() if (r["_earliest"] or r["_pf_created"]) else None
        del r["_nw"], r["_earliest"], r["_pf_created"]
    return out


def write_audit(db: Session, admin: User, action_type: str, entity_type: str, entity_id,
                previous=None, new=None, reason=None, heat_id=None, transaction_id=None):
    import json
    db.add(AdminAuditLog(admin_id=admin.id, admin_email=admin.email or admin.public_user_id,
                         action_type=action_type, entity_type=entity_type, entity_id=str(entity_id),
                         previous_value=json.dumps(previous, default=str) if previous is not None else None,
                         new_value=json.dumps(new, default=str) if new is not None else None,
                         reason=reason, heat_id=heat_id, transaction_id=transaction_id))
    db.flush()


# ---------------------------------------------------------------- allocation / heats
def allocate_player_to_heat(db: Session, heat: Heat, player: User, event_id: str | None = None):
    """Idempotent: no-op if a portfolio already exists for this heat+player."""
    if get_portfolio(db, heat.id, player.id) is not None:
        return False
    db.add(Portfolio(heat_id=heat.id, player_id=player.id, total_cash=INITIAL_CASH, reserved_cash=Decimal("0")))
    db.flush()
    db.add(TransactionLedger(heat_id=heat.id, player_id=player.id, entry_type="INITIAL_ALLOCATION_CASH",
                             cash_delta=INITIAL_CASH))
    for stock in db.scalars(select(Stock).where(Stock.status == "ACTIVE").order_by(Stock.symbol)).all():
        ensure_heat_price(db, heat, stock)
        db.add(PortfolioHolding(heat_id=heat.id, player_id=player.id, stock_id=stock.id,
                                total_quantity=INITIAL_QTY, reserved_quantity=0))
        db.add(TransactionLedger(heat_id=heat.id, player_id=player.id, entry_type="INITIAL_ALLOCATION_SHARES",
                                 stock_id=stock.id, quantity_delta=INITIAL_QTY, execution_price=INITIAL_LTP))
    db.flush()
    record_snapshot(db, heat, player.id, "INITIAL_ALLOCATION", event_id or f"heat:{heat.id}")
    return True


def initialize_heat(db: Session, heat: Heat):
    for stock in db.scalars(select(Stock).where(Stock.status == "ACTIVE")).all():
        ensure_heat_price(db, heat, stock)
    for player in db.scalars(select(User).where(User.role == "PLAYER").order_by(User.id)).all():
        allocate_player_to_heat(db, heat, player)
    db.flush()
    return heat


def create_and_initialize_heat(db: Session, admin: User, reason=None) -> Heat:
    comp = ensure_competition(db)
    existing_max = db.scalar(select(func.max(Heat.heat_number)).where(Heat.competition_id == comp.id)) or 0
    heat = Heat(competition_id=comp.id, heat_number=int(existing_max) + 1, status="NOT_STARTED")
    db.add(heat)
    db.flush()
    initialize_heat(db, heat)
    write_audit(db, admin, "HEAT_INITIALIZED", "heat", heat.id, previous=None,
                new={"heat_number": heat.heat_number, "status": heat.status}, reason=reason, heat_id=heat.id)
    return heat


def start_heat(db: Session, heat: Heat, admin: User, collector, reason=None):
    row = db.scalar(locked(db, select(Heat).where(Heat.id == heat.id)))
    if row.status != "NOT_STARTED":
        err("INVALID_HEAT_STATE", f"Heat is {row.status}; only NOT_STARTED can be started", 409)
    other = get_active_heat(db)
    if other is not None and other.id != row.id:
        err("ANOTHER_HEAT_ACTIVE", "Another heat is ACTIVE; stop it before starting this one", 409)
    prev = row.status
    row.status = "ACTIVE"
    row.started_at = now_utc()
    write_audit(db, admin, "TRADING_STARTED", "heat", row.id, previous=prev, new="ACTIVE", reason=reason, heat_id=row.id)
    collector.emit("COMPETITION_STATUS_UPDATED", {"heat_id": row.id, "heat_number": row.heat_number, "status": "ACTIVE"})
    db.flush()
    return row


# ---------------------------------------------------------------- reservations / termination
def release_reservations(db: Session, tx: Transaction, consumed: bool):
    for r in db.scalars(select(TransactionReservation).where(TransactionReservation.transaction_id == tx.id,
                                                            TransactionReservation.status == "ACTIVE")).all():
        if r.resource_type == "CASH":
            pf = get_portfolio(db, tx.heat_id, r.player_id)
            if pf:
                pf.reserved_cash = q2(pf.reserved_cash - r.quantity_or_amount)
        elif r.resource_type == "SHARES":
            h = get_holding(db, tx.heat_id, r.player_id, r.stock_id)
            if h:
                h.reserved_quantity -= int(r.quantity_or_amount)
        r.status = "CONSUMED" if consumed else "RELEASED"
        r.released_at = now_utc()
    db.flush()


def tx_payload(db: Session, tx: Transaction) -> dict:
    def pub(uid):
        u = db.get(User, uid)
        return {"id": uid, "public_user_id": u.public_user_id if u else None, "name": u.name if u else None}
    stock = db.get(Stock, tx.stock_id)
    price = db.scalar(select(HeatStockPrice).where(HeatStockPrice.heat_id == tx.heat_id, HeatStockPrice.stock_id == tx.stock_id))
    return {"id": tx.id, "public_transaction_id": tx.public_transaction_id, "heat_id": tx.heat_id,
            "buyer": pub(tx.buyer_id), "seller": pub(tx.seller_id), "dmat": pub(tx.dmat_id),
            "stock": {"id": tx.stock_id, "symbol": stock.symbol if stock else None, "name": stock.name if stock else None},
            "quantity": tx.quantity, "execution_price": str(tx.execution_price),
            "total_amount": str(tx.total_amount), "captured_ltp": str(tx.captured_ltp),
            "current_ltp": str(price.current_ltp) if price else str(tx.captured_ltp),
            "previous_ltp": str(tx.previous_ltp) if tx.previous_ltp is not None else None,
            "updated_ltp": str(tx.updated_ltp) if tx.updated_ltp is not None else None,
            "status": tx.status, "sequence_number": tx.sequence_number,
            "created_at": as_utc(tx.created_at).isoformat(), "expires_at": as_utc(tx.expires_at).isoformat(),
            "buyer_confirmed_at": as_utc(tx.buyer_confirmed_at).isoformat() if tx.buyer_confirmed_at else None,
            "seller_confirmed_at": as_utc(tx.seller_confirmed_at).isoformat() if tx.seller_confirmed_at else None,
            "executed_at": as_utc(tx.executed_at).isoformat() if tx.executed_at else None}


def _broadcast_tx(collector, event_type, db, tx, extra=None):
    payload = tx_payload(db, tx)
    if extra:
        payload.update(extra)
    # participants + DMAT + every admin dashboard; send_to de-duplicates ids
    admin_ids = db.scalars(select(User.id).where(User.role == "ADMIN")).all()
    collector.emit(event_type, payload, user_ids=[tx.buyer_id, tx.seller_id, tx.dmat_id, *admin_ids])


def terminate_pending(db: Session, tx: Transaction, new_status: str, collector, event_type: str):
    """Release reservations and move a pending tx to a terminal state."""
    release_reservations(db, tx, consumed=False)
    tx.status = new_status
    tx.completed_at = now_utc()
    db.flush()
    _broadcast_tx(collector, event_type, db, tx)


def is_expired(tx: Transaction) -> bool:
    return tx.status in PENDING_STATUSES and as_utc(tx.expires_at) <= now_utc()


def expire_if_needed(db: Session, tx: Transaction, collector) -> bool:
    if is_expired(tx):
        terminate_pending(db, tx, "EXPIRED", collector, "TRANSACTION_EXPIRED")
        try_execute_blocked(db, tx.heat_id, tx.stock_id, collector)
        return True
    return False


def invalidate_tx(db: Session, tx: Transaction, collector):
    if tx.status in PENDING_STATUSES:
        terminate_pending(db, tx, "INVALIDATED", collector, "TRANSACTION_INVALIDATED")


def cancel_pending_for_player(db: Session, player_id: int, collector):
    txs = db.scalars(select(Transaction).where(
        ((Transaction.buyer_id == player_id) | (Transaction.seller_id == player_id)),
        Transaction.status.in_(PENDING_STATUSES))).all()
    stocks = set()
    for tx in txs:
        stocks.add((tx.heat_id, tx.stock_id))
        terminate_pending(db, tx, "CANCELLED", collector, "TRANSACTION_CANCELLED")
    for heat_id, stock_id in stocks:
        try_execute_blocked(db, heat_id, stock_id, collector)
    return txs


# ---------------------------------------------------------------- settlement
def _both_confirmed(tx: Transaction) -> bool:
    return tx.buyer_confirmed_at is not None and tx.seller_confirmed_at is not None


def settle(db: Session, tx: Transaction, collector):
    """Atomic settlement. Caller holds logical locks via this function's queries."""
    heat = db.scalar(locked(db, select(Heat).where(Heat.id == tx.heat_id)))
    if heat is None or heat.status != "ACTIVE":
        err("COMPETITION_NOT_ACTIVE", "Competition is not ACTIVE", 409)
    price = db.scalar(locked(db, select(HeatStockPrice).where(
        HeatStockPrice.heat_id == tx.heat_id, HeatStockPrice.stock_id == tx.stock_id)))
    if price is None or tx.captured_price_version != price.price_version:
        invalidate_tx(db, tx, collector)
        err("STALE_PRICE_VERSION", "Stock price changed since this request was created; a fresh request is required", 409)
    total = tx.total_amount
    # lock portfolios in player-id order (consistent ordering)
    pfs = {}
    for pid in sorted([tx.buyer_id, tx.seller_id]):
        pfs[pid] = db.scalar(locked(db, select(Portfolio).where(Portfolio.heat_id == tx.heat_id, Portfolio.player_id == pid)))
    buyer_pf, seller_pf = pfs[tx.buyer_id], pfs[tx.seller_id]
    if buyer_pf is None or seller_pf is None:
        err("PORTFOLIO_NOT_FOUND", "Portfolio missing for a participant", 409)
    if buyer_pf.total_cash - buyer_pf.reserved_cash < 0 or buyer_pf.reserved_cash < total:
        err("INSUFFICIENT_CASH", "Buyer reserved cash insufficient at settlement", 409)
    seller_h = db.scalar(locked(db, select(PortfolioHolding).where(
        PortfolioHolding.heat_id == tx.heat_id, PortfolioHolding.player_id == tx.seller_id,
        PortfolioHolding.stock_id == tx.stock_id)))
    buyer_h = get_holding(db, tx.heat_id, tx.buyer_id, tx.stock_id)
    if buyer_h is None:
        buyer_h = PortfolioHolding(heat_id=tx.heat_id, player_id=tx.buyer_id, stock_id=tx.stock_id,
                                   total_quantity=0, reserved_quantity=0)
        db.add(buyer_h)
        db.flush()
    if seller_h is None or seller_h.reserved_quantity < tx.quantity:
        err("INSUFFICIENT_SHARES", "Seller reserved shares insufficient at settlement", 409)
    # consume reservations (cash+shares)
    release_reservations(db, tx, consumed=True)
    # move money + shares
    buyer_pf.total_cash = q2(buyer_pf.total_cash - total)
    seller_pf.total_cash = q2(seller_pf.total_cash + total)
    buyer_h.total_quantity += tx.quantity
    seller_h.total_quantity -= tx.quantity
    if buyer_pf.total_cash - buyer_pf.reserved_cash < 0 or seller_h.total_quantity - seller_h.reserved_quantity < 0:
        err("NEGATIVE_BALANCE", "Settlement would create a negative balance", 409)
    # LTP update
    tx.previous_ltp = price.current_ltp
    price.current_ltp = tx.execution_price
    price.price_version += 1
    price.updated_at = now_utc()
    tx.updated_ltp = price.current_ltp
    tx.status = "EXECUTED"
    tx.executed_at = now_utc()
    tx.completed_at = tx.executed_at
    db.add(TransactionLedger(transaction_id=tx.id, heat_id=tx.heat_id, player_id=tx.buyer_id,
                             entry_type="BUY", cash_delta=q2(-total), stock_id=tx.stock_id,
                             quantity_delta=tx.quantity, execution_price=tx.execution_price))
    db.add(TransactionLedger(transaction_id=tx.id, heat_id=tx.heat_id, player_id=tx.seller_id,
                             entry_type="SELL", cash_delta=total, stock_id=tx.stock_id,
                             quantity_delta=-tx.quantity, execution_price=tx.execution_price))
    db.flush()
    # snapshots: affected players + every holder of this stock (LTP moved)
    snapshot_stock_holders(db, tx.heat_id, tx.stock_id, "TRANSACTION_EXECUTED", tx.public_transaction_id)
    _broadcast_tx(collector, "TRANSACTION_EXECUTED", db, tx)
    collector.emit("STOCK_LTP_UPDATED", {"stock_id": tx.stock_id, "heat_id": tx.heat_id,
                                         "ltp": str(price.current_ltp), "previous_ltp": str(tx.previous_ltp),
                                         "price_version": price.price_version})
    collector.emit("PORTFOLIO_UPDATED", {"heat_id": tx.heat_id, "player_ids": [tx.buyer_id, tx.seller_id]},
                   user_ids=[tx.buyer_id, tx.seller_id])
    collector.emit("CASH_BALANCE_UPDATED", {"heat_id": tx.heat_id, "player_ids": [tx.buyer_id, tx.seller_id]},
                   user_ids=[tx.buyer_id, tx.seller_id])
    collector.emit("LEADERBOARD_UPDATED", {"heat_id": tx.heat_id})
    # cascade: later pending requests for this stock were based on the old LTP
    later = db.scalars(select(Transaction).where(Transaction.heat_id == tx.heat_id,
                                                 Transaction.stock_id == tx.stock_id,
                                                 Transaction.sequence_number > tx.sequence_number,
                                                 Transaction.status.in_(PENDING_STATUSES))
                       .order_by(Transaction.sequence_number.asc())).all()
    for lt in later:
        invalidate_tx(db, lt, collector)
    return tx


def attempt_execute(db: Session, tx: Transaction, collector):
    """Execute tx if both confirmed, no earlier pending tx for same stock, price fresh."""
    if tx.status not in PENDING_STATUSES or not _both_confirmed(tx):
        return tx
    if expire_if_needed(db, tx, collector):
        return tx
    earlier = db.scalar(select(Transaction).where(Transaction.heat_id == tx.heat_id,
                                                   Transaction.stock_id == tx.stock_id,
                                                   Transaction.sequence_number < tx.sequence_number,
                                                   Transaction.status.in_(PENDING_STATUSES)))
    if earlier is not None:
        tx.status = "CONFIRMED_BY_BOTH"  # both confirmed, waiting for earlier request to resolve
        db.flush()
        return tx
    price = db.scalar(select(HeatStockPrice).where(HeatStockPrice.heat_id == tx.heat_id, HeatStockPrice.stock_id == tx.stock_id))
    if price is not None and tx.captured_price_version != price.price_version:
        invalidate_tx(db, tx, collector)
        return tx
    return settle(db, tx, collector)


def try_execute_blocked(db: Session, heat_id: int, stock_id: int, collector):
    """After a tx terminates without executing, the next fully-confirmed tx may proceed."""
    while True:
        txs = db.scalars(select(Transaction).where(Transaction.heat_id == heat_id,
                                                   Transaction.stock_id == stock_id,
                                                   Transaction.status.in_(PENDING_STATUSES))
                         .order_by(Transaction.sequence_number.asc())).all()
        if not txs:
            return
        first = txs[0]
        if _both_confirmed(first) and not is_expired(first):
            before = first.status
            attempt_execute(db, first, collector)
            if first.status == "EXECUTED":
                return  # cascade already invalidated the rest
            if first.status in PENDING_STATUSES and first.status != before:
                return
            if first.status not in PENDING_STATUSES:
                continue  # invalidated/expired -> examine next
            return
        return


def sweep_expired(db: Session, collector):
    now = now_utc()
    txs = db.scalars(select(Transaction).where(Transaction.status.in_(PENDING_STATUSES),
                                               Transaction.expires_at <= now)).all()
    affected = set()
    for tx in txs:
        affected.add((tx.heat_id, tx.stock_id))
        terminate_pending(db, tx, "EXPIRED", collector, "TRANSACTION_EXPIRED")
    for heat_id, stock_id in affected:
        try_execute_blocked(db, heat_id, stock_id, collector)
    return len(txs)


def stop_heat(db: Session, heat: Heat, admin: User, collector, reason=None):
    row = db.scalar(locked(db, select(Heat).where(Heat.id == heat.id)))
    if row.status == "COMPLETED":
        err("INVALID_HEAT_STATE", "Heat already COMPLETED", 409)
    # cancels all pending + releases reservations inside this transaction;
    # settlement also requires heat ACTIVE under the same row lock ordering.
    txs = db.scalars(select(Transaction).where(Transaction.heat_id == row.id,
                                               Transaction.status.in_(PENDING_STATUSES))).all()
    for tx in txs:
        terminate_pending(db, tx, "CANCELLED", collector, "TRANSACTION_CANCELLED")
    prev = row.status
    row.status = "COMPLETED"
    row.ended_at = now_utc()
    write_audit(db, admin, "TRADING_STOPPED", "heat", row.id, previous=prev, new="COMPLETED", reason=reason, heat_id=row.id)
    collector.emit("COMPETITION_STATUS_UPDATED", {"heat_id": row.id, "heat_number": row.heat_number, "status": "COMPLETED"})
    collector.emit("LEADERBOARD_UPDATED", {"heat_id": row.id})
    db.flush()
    return row


# ---------------------------------------------------------------- transaction creation
def parse_decimal(value, field: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        err("INVALID_PRICE", f"{field} must be a number", 400)
    return d


def validate_transaction(db: Session, dmat: User, buyer_id, seller_id, stock_id, quantity, price) -> dict:
    errors: list[str] = []
    heat = get_active_heat(db)
    buyer = resolve_user(db, buyer_id, "PLAYER")
    seller = resolve_user(db, seller_id, "PLAYER")
    stock = None
    if stock_id is not None:
        try:
            stock = db.get(Stock, int(stock_id))
        except Exception:
            stock = None
    total = None
    try:
        qty_int = int(quantity)
        if isinstance(quantity, bool) or str(quantity).strip() != str(qty_int) and not isinstance(quantity, int):
            # reject floats like 1.5 passed as float; strings validated below
            if isinstance(quantity, float):
                qty_int = -1
    except Exception:
        qty_int = -1
    try:
        price_dec = q2(Decimal(str(price))) if price is not None else None
    except Exception:
        price_dec = None
    if heat is None:
        errors.append("COMPETITION_NOT_ACTIVE: no ACTIVE heat")
    if dmat.status != "ACTIVE":
        errors.append("DMAT_INACTIVE: DMAT account is not active")
    if buyer is None:
        errors.append("BUYER_NOT_FOUND: buyer does not exist")
    elif buyer.status != "ACTIVE":
        errors.append("BUYER_INACTIVE: buyer account is not active")
    if seller is None:
        errors.append("SELLER_NOT_FOUND: seller does not exist")
    elif seller.status != "ACTIVE":
        errors.append("SELLER_INACTIVE: seller account is not active")
    if buyer is not None and seller is not None and buyer.id == seller.id:
        errors.append("SAME_BUYER_SELLER: buyer and seller must be different")
    if stock is None:
        errors.append("STOCK_NOT_FOUND: stock does not exist")
    elif stock.status != "ACTIVE":
        errors.append("STOCK_INACTIVE: stock is not active")
    if qty_int is None or qty_int <= 0:
        errors.append("INVALID_QUANTITY: quantity must be a positive whole number")
    if price_dec is None or price_dec <= 0:
        errors.append("INVALID_PRICE: execution price must be greater than zero")
    buyer_info = seller_info = None
    if heat is not None and buyer is not None:
        v = valuation(db, heat, buyer.id)
        buyer_info = {"id": buyer.id, "public_user_id": buyer.public_user_id, "name": buyer.name,
                      "available_cash": v["available_cash"], "total_cash": v["total_cash"], "reserved_cash": v["reserved_cash"]}
        if price_dec and price_dec > 0 and qty_int > 0:
            total = q2(price_dec * qty_int)
            if Decimal(v["available_cash"]) < total:
                errors.append("INSUFFICIENT_CASH: buyer available cash is less than quantity x price")
    if heat is not None and seller is not None and stock is not None:
        h = get_holding(db, heat.id, seller.id, stock.id)
        avail = (h.total_quantity - h.reserved_quantity) if h else 0
        seller_info = {"id": seller.id, "public_user_id": seller.public_user_id, "name": seller.name,
                       "stock_id": stock.id, "available_shares": avail,
                       "total_shares": h.total_quantity if h else 0, "reserved_shares": h.reserved_quantity if h else 0}
        if qty_int > 0 and avail < qty_int:
            errors.append("INSUFFICIENT_SHARES: seller does not have enough available shares")
    return {"valid": not errors, "errors": errors, "heat_id": heat.id if heat else None,
            "buyer": buyer_info, "seller": seller_info,
            "stock": {"id": stock.id, "symbol": stock.symbol, "name": stock.name} if stock else None,
            "quantity": qty_int if qty_int and qty_int > 0 else quantity,
            "execution_price": str(price_dec) if price_dec else None,
            "total_amount": str(total) if total else None,
            "_buyer": buyer, "_seller": seller, "_stock": stock, "_heat": heat,
            "_qty": qty_int, "_price": price_dec, "_total": total}


def create_transaction(db: Session, dmat: User, buyer_id, seller_id, stock_id, quantity, price,
                       idempotency_key: str | None, collector) -> Transaction:
    if idempotency_key:
        existing = db.scalar(select(Transaction).where(Transaction.dmat_id == dmat.id,
                                                      Transaction.idempotency_key == idempotency_key))
        if existing is not None:
            return existing
    res = validate_transaction(db, dmat, buyer_id, seller_id, stock_id, quantity, price)
    if not res["valid"]:
        err("VALIDATION_FAILED", "; ".join(res["errors"]), 400)
    heat, buyer, seller, stock = res["_heat"], res["_buyer"], res["_seller"], res["_stock"]
    qty, price_dec, total = res["_qty"], res["_price"], res["_total"]
    # Lock in documented order
    db.scalar(locked(db, select(Heat).where(Heat.id == heat.id)))
    hprice = db.scalar(locked(db, select(HeatStockPrice).where(HeatStockPrice.heat_id == heat.id, HeatStockPrice.stock_id == stock.id)))
    if hprice is None:
        hprice = ensure_heat_price(db, heat, stock)
    # re-validate availability under lock (preflight does not guarantee execution)
    res2 = validate_transaction(db, dmat, buyer.public_user_id, seller.public_user_id, stock.id, qty, price_dec)
    if not res2["valid"]:
        err("VALIDATION_FAILED", "; ".join(res2["errors"]), 409)
    pfs = {}
    for pid in sorted([buyer.id, seller.id]):
        pfs[pid] = db.scalar(locked(db, select(Portfolio).where(Portfolio.heat_id == heat.id, Portfolio.player_id == pid)))
    seller_h = db.scalar(locked(db, select(PortfolioHolding).where(
        PortfolioHolding.heat_id == heat.id, PortfolioHolding.player_id == seller.id, PortfolioHolding.stock_id == stock.id)))
    buyer_h = get_holding(db, heat.id, buyer.id, stock.id)
    if buyer_h is None:
        buyer_h = PortfolioHolding(heat_id=heat.id, player_id=buyer.id, stock_id=stock.id, total_quantity=0, reserved_quantity=0)
        db.add(buyer_h)
        db.flush()
    buyer_pf = pfs[buyer.id]
    if buyer_pf is None or Decimal(buyer_pf.total_cash - buyer_pf.reserved_cash) < total:
        err("INSUFFICIENT_CASH", "Buyer available cash changed; retry CHECK AVAILABILITY", 409)
    if seller_h is None or seller_h.total_quantity - seller_h.reserved_quantity < qty:
        err("INSUFFICIENT_SHARES", "Seller available shares changed; retry CHECK AVAILABILITY", 409)
    seq = next_counter(db, "transaction_sequence")
    created = now_utc()
    tx = Transaction(public_transaction_id=f"TX{seq:06d}", heat_id=heat.id, buyer_id=buyer.id,
                     seller_id=seller.id, dmat_id=dmat.id, stock_id=stock.id, quantity=qty,
                     execution_price=price_dec, total_amount=total, captured_ltp=hprice.current_ltp,
                     captured_price_version=hprice.price_version, status="PENDING",
                     sequence_number=seq, idempotency_key=idempotency_key,
                     created_at=created, expires_at=created + timedelta(seconds=TX_TTL_SECONDS))
    db.add(tx)
    db.flush()
    buyer_pf.reserved_cash = q2(buyer_pf.reserved_cash + total)
    seller_h.reserved_quantity += qty
    db.add(TransactionReservation(transaction_id=tx.id, player_id=buyer.id, resource_type="CASH",
                                  quantity_or_amount=total))
    db.add(TransactionReservation(transaction_id=tx.id, player_id=seller.id, resource_type="SHARES",
                                  stock_id=stock.id, quantity_or_amount=Decimal(qty)))
    db.flush()
    _broadcast_tx(collector, "TRANSACTION_CREATED", db, tx)
    _broadcast_tx(collector, "TRANSACTION_CONFIRMATION_REQUIRED", db, tx)
    collector.emit("PORTFOLIO_UPDATED", {"heat_id": heat.id, "player_ids": [buyer.id, seller.id]},
                   user_ids=[buyer.id, seller.id])
    return tx


def confirm_or_reject(db: Session, tx_id: int, player: User, decision: str, collector) -> Transaction:
    tx = db.scalar(locked(db, select(Transaction).where(Transaction.id == tx_id)))
    if tx is None:
        err("TRANSACTION_NOT_FOUND", "Transaction not found", 404)
    if player.id not in (tx.buyer_id, tx.seller_id):
        err("NOT_A_PARTICIPANT", "Only the buyer or seller of this transaction can respond", 403)
    if player.status != "ACTIVE":
        err("PLAYER_INACTIVE", "Frozen/inactive players cannot confirm transactions", 403)
    if expire_if_needed(db, tx, collector):
        db.commit()  # expiry (incl. any unblocked settlement) must persist despite the error response
        collector.committed = True
        err("TRANSACTION_EXPIRED", "This transaction has expired (30s)", 409)
    if tx.status not in PENDING_STATUSES:
        err("TRANSACTION_NOT_PENDING", f"Transaction is {tx.status} and cannot be changed", 409)
    is_buyer = player.id == tx.buyer_id
    already = (tx.buyer_confirmed_at is not None) if is_buyer else (tx.seller_confirmed_at is not None)
    if decision == "CONFIRMED" and already:
        err("ALREADY_CONFIRMED", "You have already confirmed this transaction", 409)
    db.add(PlayerConfirmationEvent(transaction_id=tx.id, player_id=player.id, decision=decision))
    db.flush()
    if decision == "REJECTED":
        terminate_pending(db, tx, "REJECTED", collector, "TRANSACTION_REJECTED")
        try_execute_blocked(db, tx.heat_id, tx.stock_id, collector)
        return tx
    # CONFIRMED
    if is_buyer:
        tx.buyer_confirmed_at = now_utc()
    else:
        tx.seller_confirmed_at = now_utc()
    if tx.buyer_confirmed_at and tx.seller_confirmed_at:
        _broadcast_tx(collector, "TRANSACTION_CONFIRMED", db, tx)
        return attempt_execute(db, tx, collector)
    tx.status = "CONFIRMED_BY_BUYER" if tx.buyer_confirmed_at else "CONFIRMED_BY_SELLER"
    db.flush()
    _broadcast_tx(collector, "TRANSACTION_CONFIRMED", db, tx)
    collector.emit("PORTFOLIO_UPDATED", {"heat_id": tx.heat_id, "player_ids": [tx.buyer_id, tx.seller_id]},
                   user_ids=[tx.buyer_id, tx.seller_id])
    return tx
