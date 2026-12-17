import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_app.db")
os.environ.setdefault("ADMIN_EMAIL", "admin@example.com")
os.environ.setdefault("ADMIN_PASSWORD", "Admin@123")

import pytest
from fastapi.testclient import TestClient
from app.db import engine, Base, SessionLocal
from app.main import app
from app.models import User, Stock, Transaction
from app.security import hash_password
from app import services as svc
from decimal import Decimal

STOCKS = [("ALPH", "Alpha"), ("BETA", "Beta"), ("GAMM", "Gamma"), ("DELT", "Delta"), ("EPSI", "Epsilon")]


@pytest.fixture(autouse=True)
def fresh_db():
    from app import security as _sec
    _sec._failures.clear()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def make_admin(db):
    from sqlalchemy import select as _s
    u = db.scalar(_s(User).where(User.email == "admin@example.com"))
    if u is None:
        u = User(public_user_id="A0001", name="Admin", email="admin@example.com",
                 password_hash=hash_password("Admin@123"), role="ADMIN", status="ACTIVE")
        db.add(u); db.commit()
    return u


def make_stock(db, sym="ALPH", name="Alpha"):
    s = Stock(symbol=sym, name=name, status="ACTIVE")
    db.add(s); db.commit(); return s


def api_login(client, role, identifier, password):
    return client.post("/api/auth/login", json={"role": role, "identifier": identifier, "password": password},
                       headers={"X-Requested-With": "XMLHttpRequest"})


@pytest.fixture()
def world(client):
    """Admin logged in, 5 stocks, 2 players, 1 dmat, initialized+started heat."""
    db = SessionLocal()
    try:
        admin = make_admin(db)
        stocks = [make_stock(db, s, n) for s, n in STOCKS]
        r = api_login(client, "ADMIN", "admin@example.com", "Admin@123")
        assert r.status_code == 200, r.text
        ids = {}
        for i, name in enumerate(["Buyer One", "Seller Two"], 1):
            r = client.post("/api/admin/players", json={"name": name, "password": "player123"},
                            headers={"X-Requested-With": "XMLHttpRequest"})
            assert r.status_code == 200, r.text
            ids[f"player{i}"] = r.json()
        r = client.post("/api/admin/dmats", json={"name": "Dmat One", "password": "dmat123"},
                        headers={"X-Requested-With": "XMLHttpRequest"})
        assert r.status_code == 200, r.text
        ids["dmat"] = r.json()
        r = client.post("/api/admin/heats", json={}, headers={"X-Requested-With": "XMLHttpRequest"})
        assert r.status_code == 200, r.text
        ids["heat"] = r.json()
        r = client.post(f"/api/admin/heats/{ids['heat']['id']}/start", json={},
                        headers={"X-Requested-With": "XMLHttpRequest"})
        assert r.status_code == 200, r.text
        ids["stocks"] = stocks
        return ids
    finally:
        db.close()


def reauth(client, scope):
    r = client.post("/api/admin/reauth", json={"email": "admin@example.com", "password": "Admin@123", "scope": scope},
                    headers={"X-Requested-With": "XMLHttpRequest"})
    assert r.status_code == 200, r.text
    return r.json()["reauth_token"]


def player_client():
    c = TestClient(app)
    return c


def login_player(_app, public_id):
    # Test convenience: prior throwaway clients are discarded, so revoke their
    # sessions first (simulates that browser having logged out). The dedicated
    # single-session test bypasses this helper and uses api_login directly.
    from sqlalchemy import select as _sel
    db = SessionLocal()
    try:
        u = db.scalar(_sel(User).where(User.public_user_id == public_id))
        if u:
            from app.security import revoke_user_sessions
            revoke_user_sessions(db, u.id)
            db.commit()
    finally:
        db.close()
    c = TestClient(app)
    r = api_login(c, "PLAYER", public_id, "player123")
    assert r.status_code == 200, r.text
    return c


def login_dmat():
    c = TestClient(app)
    r = api_login(c, "DMAT", "D0001", "dmat123")
    assert r.status_code == 200, r.text
    return c


HDR = {"X-Requested-With": "XMLHttpRequest"}


def create_tx(dmat_c, buyer, seller, stock_id, qty=10, price="1005", key=None):
    body = {"buyer_id": buyer, "seller_id": seller, "stock_id": stock_id, "quantity": qty, "execution_price": price}
    if key:
        body["idempotency_key"] = key
    return dmat_c.post("/api/dmat/transactions", json=body, headers=HDR)


def confirm_both(tx, buyer_pub, seller_pub):
    b = login_player(app, buyer_pub)
    s = login_player(app, seller_pub)
    rb = b.post(f"/api/player/transactions/{tx['id']}/confirm", json={}, headers=HDR)
    rs = s.post(f"/api/player/transactions/{tx['id']}/confirm", json={}, headers=HDR)
    return rb, rs, b, s


def get_tx(tx_id):
    db = SessionLocal()
    try:
        return db.get(Transaction, tx_id)
    finally:
        db.close()


def profile_of(public_id):
    c = login_player(app, public_id)
    r = c.get("/api/player/profile")
    assert r.status_code == 200, r.text
    return r.json()
