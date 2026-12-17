from .conftest import *  # noqa
from decimal import Decimal


def test_stop_cancels_pending_and_blocks_new(world):
    d = login_dmat()
    tx = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 10, "1000").json()
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    hid = world["heat"]["id"]
    r = admin_c.post(f"/api/admin/heats/{hid}/stop", json={}, headers=HDR)
    assert r.status_code == 200 and r.json()["status"] == "COMPLETED"
    assert get_tx(tx["id"]).status == "CANCELLED"
    assert Decimal(profile_of("P0001")["available_cash"]) == Decimal("500000.00")
    r = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 1, "1000")
    assert r.status_code == 400 and "COMPETITION_NOT_ACTIVE" in r.text


def test_second_heat_fresh_allocations_history_preserved(world):
    # execute something in heat 1
    d = login_dmat()
    tx = create_tx(d, "P0001", "P0002", world["stocks"][0].id, 10, "1200").json()
    confirm_both(tx, "P0001", "P0002")
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    hid = world["heat"]["id"]
    admin_c.post(f"/api/admin/heats/{hid}/stop", json={}, headers=HDR)
    r = admin_c.post("/api/admin/heats", json={}, headers=HDR)
    assert r.status_code == 200, r.text
    heat2 = r.json()
    assert heat2["heat_number"] == 2 and heat2["status"] == "NOT_STARTED"
    p = profile_of("P0001")
    assert Decimal(p["net_worth"]) == Decimal("1000000.00")
    assert all(h["quantity"] == 100 and Decimal(h["ltp"]) == Decimal("1000.00") for h in p["holdings"])
    # heat 1 history intact
    hist = admin_c.get(f"/api/admin/transactions?heat_id={hid}").json()
    assert hist["total"] == 1 and hist["items"][0]["status"] == "EXECUTED"
    lb1 = admin_c.get(f"/api/admin/leaderboard?heat_id={hid}").json()
    assert Decimal(lb1["rankings"][0]["pnl"]) > 0  # LTP 1200 in heat1


def test_cannot_start_second_heat_while_active(world):
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    r = admin_c.post("/api/admin/heats", json={}, headers=HDR)
    assert r.status_code == 409


def test_player_created_after_heat_init_gets_allocation(world):
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    r = admin_c.post("/api/admin/players", json={"name": "Late Joiner", "password": "player123"}, headers=HDR)
    assert r.status_code == 200, r.text
    assert r.json()["public_user_id"] == "P0003"
    p = profile_of("P0003")
    assert Decimal(p["net_worth"]) == Decimal("1000000.00")


def test_stock_universe_fixed_after_start(world):
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    r = admin_c.post("/api/admin/stocks", json={"symbol": "ZETA", "name": "Zeta"}, headers=HDR)
    assert r.status_code == 409


def test_audit_log_records_heat_and_freeze(world):
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    pid = world["player1"]["id"]
    tok = reauth(admin_c, f"freeze:{pid}")
    admin_c.post(f"/api/admin/players/{pid}/freeze", json={"reauth_token": tok, "reason": "audit me"}, headers=HDR)
    logs = admin_c.get("/api/admin/audit-logs?action_type=PLAYER_FROZEN").json()
    assert logs["total"] == 1
    item = logs["items"][0]
    assert item["admin_email"] == "admin@example.com" and item["reason"] == "audit me"
    assert item["previous_value"] == "ACTIVE" and item["new_value"] == "FROZEN"
    heats = admin_c.get("/api/admin/audit-logs?action_type=TRADING_STARTED").json()
    assert heats["total"] >= 1
