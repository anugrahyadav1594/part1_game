from .conftest import *  # noqa
from app.db import SessionLocal
from app.models import User
from sqlalchemy import select


def test_player_login_and_me(world):
    c = login_player(app, "P0001")
    r = c.get("/api/auth/me")
    assert r.status_code == 200 and r.json()["public_user_id"] == "P0001" and r.json()["role"] == "PLAYER"


def test_invalid_credentials(client, world):
    r = api_login(client, "PLAYER", "P0001", "wrong-password")
    assert r.status_code == 401


def test_dmat_and_admin_login(world):
    d = login_dmat()
    assert d.get("/api/auth/me").json()["role"] == "DMAT"


def test_role_access_denied(client, world):
    p = login_player(app, "P0001")
    assert p.get("/api/admin/players").status_code == 403
    assert p.post("/api/dmat/transactions", json={}, headers=HDR).status_code == 403


def test_single_active_player_session(world):
    c1 = TestClient(app)
    assert api_login(c1, "PLAYER", "P0001", "player123").status_code == 200
    c2 = TestClient(app)
    r = api_login(c2, "PLAYER", "P0001", "player123")
    assert r.status_code == 409 and "ACTIVE_SESSION" in r.text
    # after logout, new device may log in
    assert c1.post("/api/auth/logout", headers=HDR).status_code == 200
    assert api_login(c2, "PLAYER", "P0001", "player123").status_code == 200


def test_admin_terminate_session(world):
    c1 = TestClient(app)
    assert api_login(c1, "PLAYER", "P0001", "player123").status_code == 200
    admin_c = TestClient(app)
    assert api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123").status_code == 200
    pid = world["player1"]["id"]
    tok = reauth(admin_c, f"terminate_session:{pid}")
    r = admin_c.post(f"/api/admin/players/{pid}/terminate-session",
                     json={"reauth_token": tok, "reason": "lost device"}, headers=HDR)
    assert r.status_code == 200, r.text
    assert api_login(TestClient(app), "PLAYER", "P0001", "player123").status_code == 200


def test_frozen_player_cannot_login(world):
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    pid = world["player1"]["id"]
    tok = reauth(admin_c, f"freeze:{pid}")
    r = admin_c.post(f"/api/admin/players/{pid}/freeze", json={"reauth_token": tok, "reason": "test"}, headers=HDR)
    assert r.status_code == 200, r.text
    assert api_login(TestClient(app), "PLAYER", "P0001", "player123").status_code == 403


def test_csrf_header_required_for_cookie_mutations(world):
    p = login_player(app, "P0001")
    r = p.post("/api/player/transactions/999/confirm", json={})  # no X-Requested-With
    assert r.status_code == 403


def test_login_rate_limit(world):
    c = TestClient(app)
    for _ in range(9):
        r = api_login(c, "PLAYER", "P0002", "bad")
    assert r.status_code == 429
