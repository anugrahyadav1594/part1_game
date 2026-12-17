from .conftest import *  # noqa
from decimal import Decimal
from datetime import timedelta
from app.db import SessionLocal
from app.models import Transaction, now_utc


def _expire(tx_id):
    db = SessionLocal()
    try:
        tx = db.get(Transaction, tx_id)
        tx.expires_at = now_utc() - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()


def test_buyer_rejection_releases(world):
    d = login_dmat()
    tx = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 10, "1000").json()
    b = login_player(app, "P0001")
    r = b.post(f"/api/player/transactions/{tx['id']}/reject", json={}, headers=HDR)
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    p = profile_of("P0001")
    assert Decimal(p["available_cash"]) == Decimal("500000.00") and Decimal(p["reserved_cash"]) == 0
    s = profile_of("P0002")
    assert all(h["reserved_quantity"] == 0 for h in s["holdings"])


def test_seller_rejection_releases(world):
    d = login_dmat()
    tx = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 10, "1000").json()
    s = login_player(app, "P0002")
    r = s.post(f"/api/player/transactions/{tx['id']}/reject", json={}, headers=HDR)
    assert r.json()["status"] == "REJECTED"
    assert Decimal(profile_of("P0001")["available_cash"]) == Decimal("500000.00")


def test_expiry_after_30_seconds(world):
    d = login_dmat()
    tx = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 10, "1000").json()
    _expire(tx["id"])
    b = login_player(app, "P0001")
    r = b.post(f"/api/player/transactions/{tx['id']}/confirm", json={}, headers=HDR)
    assert r.status_code == 409
    assert get_tx(tx["id"]).status == "EXPIRED"
    assert Decimal(profile_of("P0001")["available_cash"]) == Decimal("500000.00")


def test_dmat_cancel_own_only(world):
    d = login_dmat()
    tx = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 5, "1000").json()
    r = d.post(f"/api/dmat/transactions/{tx['id']}/cancel", json={}, headers=HDR)
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    assert Decimal(profile_of("P0001")["available_cash"]) == Decimal("500000.00")


def test_duplicate_confirmation_rejected(world):
    d = login_dmat()
    tx = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 5, "1000").json()
    b = login_player(app, "P0001")
    assert b.post(f"/api/player/transactions/{tx['id']}/confirm", json={}, headers=HDR).status_code == 200
    r = b.post(f"/api/player/transactions/{tx['id']}/confirm", json={}, headers=HDR)
    assert r.status_code == 409 and "ALREADY_CONFIRMED" in r.text


def test_non_participant_cannot_confirm(world):
    # P0002 is seller; create a third player as bystander
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    admin_c.post("/api/admin/players", json={"name": "Third", "password": "player123"}, headers=HDR)
    d = login_dmat()
    tx = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 5, "1000").json()
    t = login_player(app, "P0003")
    assert t.post(f"/api/player/transactions/{tx['id']}/confirm", json={}, headers=HDR).status_code == 403


def test_validation_errors(world):
    d = login_dmat()
    sid = world["stocks"][0].id
    cases = [
        (("P0001", "P0001", sid, 1, "1000"), "SAME_BUYER_SELLER"),
        (("PX999", "P0002", sid, 1, "1000"), "BUYER_NOT_FOUND"),
        (("P0001", "P0002", sid, 0, "1000"), "INVALID_QUANTITY"),
        (("P0001", "P0002", sid, 1, "-5"), "INVALID_PRICE"),
        (("P0001", "P0002", sid, 999999, "1000"), "INSUFFICIENT_SHARES"),
        (("P0001", "P0002", sid, 600, "1000"), "INSUFFICIENT_CASH"),  # 600k > 500k cash (checked before shares? both may appear)
    ]
    for (buyer, seller, stock, qty, price), code in cases:
        r = d.post("/api/dmat/transactions/validate",
                   json={"buyer_id": buyer, "seller_id": seller, "stock_id": stock, "quantity": qty, "execution_price": price},
                   headers=HDR)
        assert r.status_code == 200, r.text
        assert not r.json()["valid"] and any(code in e for e in r.json()["errors"]), (code, r.json())


def test_idempotency_key_prevents_duplicate(world):
    d = login_dmat()
    sid = world["stocks"][0].id
    t1 = create_tx(d, "P0001", "P0002", sid, 10, "1000", key="key-1").json()
    t2 = create_tx(d, "P0001", "P0002", sid, 10, "1000", key="key-1").json()
    assert t1["id"] == t2["id"]
    # only one reservation taken
    assert Decimal(profile_of("P0001")["available_cash"]) == Decimal("490000.00")


def test_no_double_spend_cash(world):
    d = login_dmat()
    sid = world["stocks"][0].id
    # reserve almost all cash on stock1, then second request on stock2 must fail preflight
    r1 = create_tx(d, "P0001", "P0002", sid, 490, "1000")  # seller only has 100 -> use 90
    assert r1.status_code == 400  # insufficient shares, as expected for 490
    tx = create_tx(d, "P0001", "P0002", sid, 90, "1000").json()  # reserves 90k... need bigger: use price
    # instead reserve 490k via price 5445 x 90 = 490,050
    b = login_player(app, "P0001")
    b.post(f"/api/player/transactions/{tx['id']}/reject", json={}, headers=HDR)
    big = create_tx(d, "P0001", "P0002", sid, 90, "5444").json()  # 489,960 reserved
    r2 = create_tx(d, "P0001", "P0002", world["stocks"][1].id, 90, "1000")
    assert r2.status_code == 400 and "INSUFFICIENT_CASH" in r2.text


def test_frozen_participant_blocked_and_pending_cancelled(world):
    d = login_dmat()
    tx = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 10, "1000").json()
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    pid = world["player2"]["id"]
    tok = reauth(admin_c, f"freeze:{pid}")
    r = admin_c.post(f"/api/admin/players/{pid}/freeze", json={"reauth_token": tok, "reason": "misconduct"}, headers=HDR)
    assert r.status_code == 200, r.text
    assert get_tx(tx["id"]).status == "CANCELLED"
    assert Decimal(profile_of("P0001")["available_cash"]) == Decimal("500000.00")
    # new transactions involving frozen seller fail validation
    r = d.post("/api/dmat/transactions/validate",
               json={"buyer_id": "P0001", "seller_id": "P0002", "stock_id": world["stocks"][0].id,
                     "quantity": 1, "execution_price": "1000"}, headers=HDR)
    assert any("SELLER_INACTIVE" in e for e in r.json()["errors"])


def test_arbitrary_positive_price_allowed(world):
    d = login_dmat()
    tx = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 2, "2500.75")
    assert tx.status_code == 200, tx.text
    assert tx.json()["execution_price"] == "2500.75"


def test_transaction_search_filters(world):
    d = login_dmat()
    tx = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 3, "1000").json()
    confirm_both(tx, "P0001", "P0002")
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    r = admin_c.get(f"/api/admin/transactions?buyer_id=P0001&status=EXECUTED")
    assert r.json()["total"] == 1
    r = admin_c.get(f"/api/admin/transactions?public_transaction_id={tx['public_transaction_id']}")
    assert r.json()["total"] == 1 and r.json()["items"][0]["executed_at"]
    r = admin_c.get("/api/admin/transactions?seller_id=P0001")
    assert r.json()["total"] == 0
