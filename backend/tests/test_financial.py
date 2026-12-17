from .conftest import *  # noqa
from decimal import Decimal


def test_initial_allocation(world):
    p = profile_of("P0001")
    assert Decimal(p["available_cash"]) == Decimal("500000.00")
    assert Decimal(p["net_worth"]) == Decimal("1000000.00")
    assert Decimal(p["pnl"]) == Decimal("0.00")
    assert len(p["holdings"]) == 5
    for h in p["holdings"]:
        assert h["quantity"] == 100 and Decimal(h["ltp"]) == Decimal("1000.00")
        assert Decimal(h["market_value"]) == Decimal("100000.00")


def test_double_initialize_is_idempotent(world):
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    hid = world["heat"]["id"]
    r = admin_c.post(f"/api/admin/heats/{hid}/initialize", json={}, headers=HDR)
    assert r.status_code == 200
    p = profile_of("P0001")
    assert Decimal(p["available_cash"]) == Decimal("500000.00")
    assert all(h["quantity"] == 100 for h in p["holdings"])


def test_successful_transaction_updates_everything(world):
    d = login_dmat()
    stock_id = world["stocks"][0].id
    r = create_tx(d, "P0001", "P0002", stock_id, 10, "1005")
    assert r.status_code == 200, r.text
    tx = r.json()
    assert tx["status"] == "PENDING" and tx["public_transaction_id"].startswith("TX")
    # reservations reduce availability, not totals/net worth
    buyer = profile_of("P0001")
    assert Decimal(buyer["available_cash"]) == Decimal("500000") - Decimal("10050")
    assert Decimal(buyer["net_worth"]) == Decimal("1000000.00")
    rb, rs, _, _ = confirm_both(tx, "P0001", "P0002")
    assert rb.status_code == 200 and rs.status_code == 200, (rb.text, rs.text)
    assert rs.json()["status"] == "EXECUTED"
    buyer, seller = profile_of("P0001"), profile_of("P0002")
    assert Decimal(buyer["available_cash"]) == Decimal("489950.00") and Decimal(buyer["reserved_cash"]) == 0
    assert Decimal(seller["available_cash"]) == Decimal("510050.00")
    bh = [h for h in buyer["holdings"] if h["stock_id"] == stock_id][0]
    sh = [h for h in seller["holdings"] if h["stock_id"] == stock_id][0]
    assert bh["quantity"] == 110 and sh["quantity"] == 90
    assert Decimal(bh["ltp"]) == Decimal("1005.00")  # LTP became execution price
    # Authoritative P&L = net worth - 1,000,000 (no double counting):
    # buyer: cash -10,050, ALPH 110x1005 vs 100x1000 = +10,550 -> +500
    # seller: cash +10,050, ALPH 90x1005 vs 100x1000 = -9,550 -> +500
    assert Decimal(buyer["pnl"]) == Decimal("500.00")
    assert Decimal(seller["pnl"]) == Decimal("500.00")


def test_ltp_adjustment_revalues_and_audits(client, world):
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    stock_id = world["stocks"][0].id
    tok = reauth(admin_c, f"ltp:{stock_id}")
    r = admin_c.post("/api/admin/adjustments/ltp",
                     json={"stock_id": stock_id, "reauth_token": tok, "reason": "news move", "new_ltp": "1100"},
                     headers=HDR)
    assert r.status_code == 200, r.text
    p = profile_of("P0001")
    assert Decimal(p["pnl"]) == Decimal("10000.00")  # 100 shares x +100
    logs = admin_c.get("/api/admin/audit-logs?action_type=LTP_ADJUSTED").json()
    assert logs["total"] == 1 and logs["items"][0]["reason"] == "news move"


def test_adjustment_requires_valid_reauth_and_reason(client, world):
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    pid = world["player1"]["id"]
    # no token
    r = admin_c.post("/api/admin/adjustments/cash",
                     json={"player_id": pid, "reauth_token": "bogus", "reason": "x reason", "delta": "100"}, headers=HDR)
    assert r.status_code == 403
    # token reused (single-use)
    tok = reauth(admin_c, f"cash:{pid}")
    body = {"player_id": pid, "reauth_token": tok, "reason": "prize", "delta": "100"}
    assert admin_c.post("/api/admin/adjustments/cash", json=body, headers=HDR).status_code == 200
    assert admin_c.post("/api/admin/adjustments/cash", json=body, headers=HDR).status_code == 403
    # wrong admin password for reauth
    r = admin_c.post("/api/admin/reauth", json={"email": "admin@example.com", "password": "nope", "scope": f"cash:{pid}"}, headers=HDR)
    assert r.status_code == 401
    # missing/short reason rejected by schema
    tok2 = reauth(admin_c, f"cash:{pid}")
    r = admin_c.post("/api/admin/adjustments/cash",
                     json={"player_id": pid, "reauth_token": tok2, "reason": "x", "delta": "1"}, headers=HDR)
    assert r.status_code == 422
    assert Decimal(profile_of("P0001")["available_cash"]) == Decimal("500100.00")


def test_cash_adjustment_below_reserved_rejected(world):
    d = login_dmat()
    stock_id = world["stocks"][0].id
    tx = create_tx(d, "P0001", "P0002", stock_id, 10, "1000").json()  # reserves 10000
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    pid = world["player1"]["id"]
    tok = reauth(admin_c, f"cash:{pid}")
    r = admin_c.post("/api/admin/adjustments/cash",
                     json={"player_id": pid, "reauth_token": tok, "reason": "drain", "new_total_cash": "5000"}, headers=HDR)
    assert r.status_code == 409


def test_leaderboard_tiebreak_earliest_attainment(world):
    admin_c = TestClient(app)
    api_login(admin_c, "ADMIN", "admin@example.com", "Admin@123")
    lb = admin_c.get("/api/admin/leaderboard").json()
    assert len(lb["rankings"]) == 2
    assert lb["rankings"][0]["rank"] == 1
    # give P0002 +1000 cash first, then P0001 +1000 -> equal net worth, P0002 attained earlier -> ranks first
    p2, p1 = world["player2"]["id"], world["player1"]["id"]
    for pid in (p2, p1):
        tok = reauth(admin_c, f"cash:{pid}")
        r = admin_c.post("/api/admin/adjustments/cash",
                         json={"player_id": pid, "reauth_token": tok, "reason": "bonus", "delta": "1000"}, headers=HDR)
        assert r.status_code == 200, r.text
    lb = admin_c.get("/api/admin/leaderboard").json()
    assert lb["rankings"][0]["public_user_id"] == "P0002", lb
    assert lb["rankings"][1]["public_user_id"] == "P0001"
