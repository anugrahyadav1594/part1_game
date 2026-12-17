"""Concurrency semantics tested as deterministic interleavings (the same
server-side ordering rules that row locks enforce under true parallel load):
earlier sequence wins, later fully-confirmed request may not overtake it,
and executing the earlier request invalidates the later one (stale LTP version).
"""
from .conftest import *  # noqa
from decimal import Decimal


def test_later_cannot_overtake_earlier_same_stock(world):
    d = login_dmat()
    sid = world["stocks"][0].id
    tx1 = create_tx(d, "P0001", "P0002", sid, 10, "999").json()    # earlier, price 999
    tx2 = create_tx(d, "P0001", "P0002", sid, 10, "1005").json()   # later, price 1005
    assert tx2["sequence_number"] > tx1["sequence_number"]
    # both players confirm tx2 first
    rb, rs, _, _ = confirm_both(tx2, "P0001", "P0002")
    assert rs.status_code == 200, rs.text
    assert rs.json()["status"] == "CONFIRMED_BY_BOTH"  # blocked behind tx1, NOT executed
    # no balance moved yet
    assert Decimal(profile_of("P0001")["available_cash"]) == Decimal("500000") - Decimal("9990") - Decimal("10050")
    # now tx1 gets both confirmations -> executes at 999, tx2 invalidated (stale price)
    rb, rs, _, _ = confirm_both(tx1, "P0001", "P0002")
    assert rs.json()["status"] == "EXECUTED"
    assert get_tx(tx2["id"]).status == "INVALIDATED"
    p = profile_of("P0001")
    h = [x for x in p["holdings"] if x["stock_id"] == sid][0]
    assert Decimal(h["ltp"]) == Decimal("999.00") and h["quantity"] == 110
    # tx2 reservation released: only tx1's 9990 was spent
    assert Decimal(p["available_cash"]) == Decimal("490010.00") and Decimal(p["reserved_cash"]) == 0


def test_later_proceeds_when_earlier_rejects(world):
    d = login_dmat()
    sid = world["stocks"][0].id
    tx1 = create_tx(d, "P0001", "P0002", sid, 10, "999").json()
    tx2 = create_tx(d, "P0001", "P0002", sid, 10, "1005").json()
    rb, rs, _, _ = confirm_both(tx2, "P0001", "P0002")
    assert rs.json()["status"] == "CONFIRMED_BY_BOTH"
    # seller rejects tx1 -> tx2 (already fully confirmed) executes
    s = login_player(app, "P0002")
    r = s.post(f"/api/player/transactions/{tx1['id']}/reject", json={}, headers=HDR)
    assert r.json()["status"] == "REJECTED"
    assert get_tx(tx2["id"]).status == "EXECUTED"
    p = profile_of("P0001")
    h = [x for x in p["holdings"] if x["stock_id"] == sid][0]
    assert Decimal(h["ltp"]) == Decimal("1005.00") and h["quantity"] == 110


def test_later_proceeds_after_earlier_expires(world):
    from datetime import timedelta
    from app.db import SessionLocal
    from app.models import Transaction, now_utc
    d = login_dmat()
    sid = world["stocks"][0].id
    tx1 = create_tx(d, "P0001", "P0002", sid, 10, "999").json()
    tx2 = create_tx(d, "P0001", "P0002", sid, 10, "1005").json()
    confirm_both(tx2, "P0001", "P0002")
    db = SessionLocal()
    try:
        t = db.get(Transaction, tx1["id"])
        t.expires_at = now_utc() - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()
    # next player action on tx1 triggers lazy expiry and unblocks tx2;
    # use the admin transactions sweep (same backend sweep path) to observe
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    admin_c.get("/api/admin/transactions?limit=5")
    assert get_tx(tx1["id"]).status == "EXPIRED"
    assert get_tx(tx2["id"]).status == "EXECUTED"


def test_different_stocks_do_not_block_each_other(world):
    d = login_dmat()
    tx1 = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 10, "1000").json()
    tx2 = create_tx(d, "P0001", "P0002", world["stocks"][1].id, 10, "1010").json()
    # confirm tx2 (later sequence, different stock) fully -> executes immediately
    rb, rs, _, _ = confirm_both(tx2, "P0001", "P0002")
    assert rs.json()["status"] == "EXECUTED"
    assert get_tx(tx1["id"]).status == "PENDING"


def test_same_shares_cannot_be_double_sold(world):
    d = login_dmat()
    sid = world["stocks"][0].id
    tx1 = create_tx(d, "P0001", "P0002", sid, 80, "1000").json()  # reserves 80 of seller's 100
    r = create_tx(d, "P0001", "P0002", sid, 30, "1000")           # only 20 available now
    assert r.status_code == 400 and "INSUFFICIENT_SHARES" in r.text
    ok = create_tx(d, "P0001", "P0002", sid, 20, "1000")
    assert ok.status_code == 200, ok.text
