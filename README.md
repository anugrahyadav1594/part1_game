# News-Based Trading Competition

A physically operated, news-based trading competition platform. Players negotiate face-to-face;
DMAT operators enter the agreed deals; this application handles accounts, reservations, dual
player confirmation, atomic settlement, live LTPs, per-heat leaderboards and a full audit trail.

**Stack:** Next.js 14 + React + TypeScript + Tailwind (frontend) · FastAPI + SQLAlchemy 2 +
Pydantic (backend) · PostgreSQL (authoritative; SQLite for zero-setup local dev) · WebSockets.

> The database is the single source of truth. All money maths happens on the backend with
> `Decimal` arithmetic — never floats, never in the browser.

## Quick start (local demo, SQLite)

Python 3.11+ and Node 18+ needed.

```bash
# 1) Backend
cd backend
python3 -m venv ../.venv && ../.venv/bin/pip install -r requirements.txt
DATABASE_URL="sqlite:///./app.db" ../.venv/bin/python -m scripts.seed_demo   # demo data, heat started
DATABASE_URL="sqlite:///./app.db" ../.venv/bin/uvicorn app.main:app --port 8000

# 2) Frontend (separate terminal) — the Next dev server proxies /api + /ws to the backend
cd frontend && npm install && npm run dev        # http://localhost:3000
```

Demo logins (created by the seed):

| Role   | ID                     | Password     |
|--------|------------------------|--------------|
| Admin  | `admin@example.com`    | `Admin@123`  |
| Player | `P0001` … `P0004`      | `player123`  |
| DMAT   | `D0001`, `D0002`       | `dmat123`    |

Try it: log in as DMAT (`D0001`), enter Buyer `P0001`, Seller `P0002`, a stock, quantity and the
price you “agreed”, **CHECK AVAILABILITY → SEND CONFIRMATION**. Both players then get a 30-second
confirmation popup on their screens. Confirm in both to settle (LTP moves to the agreed price),
or reject/expire to release the reservations.

### Single-origin mode (what Docker runs)

Build the static export and let FastAPI serve UI + API + WebSocket from one origin:

```bash
cd frontend && npm run build:export            # produces frontend/out
cd ../backend && STATIC_DIR="$PWD/../frontend/out" DATABASE_URL="sqlite:///./app.db" \
  ../.venv/bin/uvicorn app.main:app --port 8000  # http://localhost:8000
```

## Docker (PostgreSQL)

```bash
cp .env.example .env        # set real passwords first
docker compose up --build   # app on http://localhost:8000, Postgres in the compose network
```

The image runs `alembic upgrade head` on start. First start creates the bootstrap admin from
`ADMIN_EMAIL`/`ADMIN_PASSWORD` (no demo players — create them in the admin dashboard, then
**Initialize Heat → Start Trading**). For split deployment use `backend/Dockerfile` (API only)
and `frontend/Dockerfile` (`BACKEND_URL` build arg). Back up with `pg_dump` from the db service.

## How a trade works

1. DMAT enters buyer, seller, stock, quantity, execution price (any positive price — the app
   never restricts it to ±1/±5; that is an offline competition rule).
2. **CHECK AVAILABILITY** re-validates everything on the backend (active competition/accounts,
   different parties, sufficient *available* cash/shares). It reserves nothing.
3. **SEND CONFIRMATION** re-validates under lock, reserves the buyer’s cash and seller’s shares,
   captures the current LTP + price version, and notifies both players (30 s to respond).
4. Each player independently confirms/rejects the exact details. Rejection, DMAT cancel, freeze
   or 30 s expiry releases reservations; expiry is enforced by a backend sweeper, not the browser.
5. On the second confirmation the settlement runs atomically: cash and shares move, both ledger
   rows are written, LTP becomes the execution price, snapshots/leaderboard update, events fan out.
   A later request for the same stock can never overtake an earlier one — if the earlier executes,
   the later is invalidated (stale price) and the DMAT must re-agree the price and send a fresh request.

## Money rules

Every player starts each heat with **₹5,00,000 cash (free) + 100 shares of each of the 5 stocks**,
LTP ₹1,000, net worth ₹10,00,000. Net worth = total cash (including reserved) + Σ qty × LTP.
P&L = net worth − ₹10,00,000. Reference price stays ₹1,000 forever. Stopping a heat cancels all
pending requests; a new heat starts with fresh allocations and previous heats remain browsable.

## Roles at a glance

- **Player:** profile/holdings/net worth/P&L, stock LTP table, confirmation popup. Nothing else.
- **DMAT:** execute-transaction form (check → send), own transaction statuses/cancel, LTP table.
- **Admin:** players & DMATs (create/freeze/passwords/sessions), stocks, cash/holding/LTP
  adjustments (**fresh re-authentication + reason required**, all audited), leaderboard,
  searchable transaction history, audit log, heat lifecycle (initialize/start/stop).
  Players get exactly one active session; admins can terminate it.

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest tests -q     # requirements-dev: pytest, httpx
```

This repository’s suite (39 tests, all passing at delivery) covers: authentication incl.
single-session & throttling; initial allocation & P&L maths; adjustments + re-auth single-use
tokens; confirm/reject/expiry/cancel; insufficient cash/shares across pending requests;
idempotency; freeze behaviour; search filters; heat lifecycle & history preservation; and the
concurrency interleavings of §8 (earlier wins, later blocked → invalidated on execution or
proceeds after earlier reject/expiry, different stocks independent). Load tests were **not**
run — see `docs/ARCHITECTURE.md` §9 before claiming 1,000-player capacity.

## Configuration

All settings are environment-driven (`backend/app/config.py`, see `.env.example`):
`DATABASE_URL`, `ADMIN_EMAIL/PASSWORD` (first-boot admin), `SESSION_TTL_HOURS`,
`COOKIE_SECURE` (HTTPS only), `CORS_ORIGINS`, `COMPETITION_NAME`, `STATIC_DIR`.

## Project layout

```
frontend/src/app/        login, /player, /dmat, /admin (Next.js App Router)
backend/app/             models, services (money + transaction engine), security,
                         events (WebSocket fan-out), routers/{auth,player,dmat,admin}
backend/alembic/         migrations (initial schema committed; upgrade verified)
backend/scripts/         seed_demo.py
backend/tests/           pytest suite
docs/ARCHITECTURE.md     schema, state machine, concurrency & security design decisions
Dockerfile               single-origin image (root) · backend/Dockerfile · frontend/Dockerfile
docker-compose.yml       PostgreSQL + single-origin app
```

Migrations: `alembic upgrade head` (the app also creates tables on first boot in dev, which is
harmless alongside migrations). API docs: `/docs` on the backend when run standalone.
