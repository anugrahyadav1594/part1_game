"""Demo seed: admin, 5 stocks, sample players/DMATs, initialized (and started) heat 1.

Usage:  python -m scripts.seed_demo [--no-start]
Env overrides: ADMIN_EMAIL / ADMIN_PASSWORD.
Demo passwords are for local use only — change them outside a demo.
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from sqlalchemy import select
from app.db import SessionLocal, engine, Base
from app.models import User, Stock
from app.security import hash_password
from app.events import EventCollector
from app import services as svc

STOCKS = [("ALPH", "Alpha Industries"), ("BETA", "Beta Retail Ltd"), ("GAMM", "Gamma Energy"),
          ("DELT", "Delta Pharma"), ("EPSI", "Epsilon Foods")]
PLAYERS = [("Asha Verma", "player123"), ("Rohan Gupta", "player123"),
           ("Priya Singh", "player123"), ("Kabir Mehta", "player123")]
DMATS = [("DMAT One", "dmat123"), ("DMAT Two", "dmat123")]


def main():
    start = "--no-start" not in sys.argv
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if db.scalar(select(User).where(User.role == "PLAYER")):
            print("Demo data already present; skipping seed.")
            return
        svc.ensure_competition(db)
        admin_email = os.getenv("ADMIN_EMAIL", "admin@example.com")
        admin_pw = os.getenv("ADMIN_PASSWORD", "Admin@123")
        if not db.scalar(select(User).where(User.role == "ADMIN")):
            db.add(User(public_user_id="A0001", name="Administrator", email=admin_email,
                        password_hash=hash_password(admin_pw), role="ADMIN", status="ACTIVE"))
        for sym, name in STOCKS:
            if not db.scalar(select(Stock).where(Stock.symbol == sym)):
                db.add(Stock(symbol=sym, name=name, status="ACTIVE"))
        db.flush()
        for name, pw in PLAYERS:
            seq = svc.next_counter(db, "player")
            db.add(User(public_user_id=f"P{seq:04d}", name=name, password_hash=hash_password(pw),
                        role="PLAYER", status="ACTIVE"))
        for name, pw in DMATS:
            seq = svc.next_counter(db, "dmat")
            db.add(User(public_user_id=f"D{seq:04d}", name=name, password_hash=hash_password(pw),
                        role="DMAT", status="ACTIVE"))
        db.flush()
        admin = db.scalar(select(User).where(User.role == "ADMIN"))
        heat = svc.create_and_initialize_heat(db, admin, reason="demo seed")
        if start:
            svc.start_heat(db, heat, admin, EventCollector(), reason="demo seed")
        db.commit()
        print(f"Seeded. Admin: {admin_email} / {admin_pw}")
        print("Players: P0001..P0004 / player123   DMATs: D0001..D0002 / dmat123")
        print(f"Heat {heat.heat_number} {'ACTIVE' if start else 'NOT_STARTED'} with 5 stocks at ₹1,000.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
