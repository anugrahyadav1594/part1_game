# Architecture — News-Based Trading Competition

## 1. Overview

The physically-operated competition happens offline (negotiation, news, decisions). This system is
only the transaction/ledger layer: accounts, reservations, dual confirmation, atomic settlement,
LTP updates, leaderboards per heat, and an immutable audit trail.

```
Browser (Player / DMAT / Admin)                PostgreSQL (source of truth)
        │  HTTPS REST (cookie session)                     ▲
        │  WSS events (notifications only)                 │ SQLAlchemy 2.x, row locks
        ▼                                                  │
┌──────────────────────────────┐      ┌───────────────────┴───────────────────┐
│ Next.js 14 (App Router, TS)  │      │ FastAPI (Python)                      │
│ /            login           │─────▶│ /api/auth  /api/player  /api/dmat     │
│ /player      profile + LTPs  │      │ /api/admin/*                          │
│ /dmat        execute + LTPs  │      │ /ws  (authenticated event fan-out)    │
│ /admin       full dashboard  │      │ background 30s-expiry sweeper (1s)    │
└──────────────────────────────┘      └───────────────────────────────────────┘
```

Deployment modes: (a) **single-origin** — FastAPI serves the Next.js static export (`STATIC_DIR`),
used by the root `Dockerfile`/compose; (b) **split** — Next server proxies `/api/*`+`/ws` to the
backend via rewrites (`BACKEND_URL`), using `frontend/Dockerfile` + `backend/Dockerfile`.

Redis is deliberately **not** required for the single-instance deployment: WebSocket fan-out is
in-process (`backend/app/events.py`), and Redis must never hold authoritative financial state.
For multi-instance backends, replace the in-process registry with Redis pub/sub fan-out keeping
the same event envelope; all money rules stay in PostgreSQL.

## 2. Database schema (ER)

All money is `NUMERIC(18,2)` (Decimal) — never float. Quantities are integers.

```
users ──< sessions                     (role PLAYER|DMAT|ADMIN, status ACTIVE|FROZEN|INACTIVE,
 │                                       public_user_id P0001/D0001/A0001, Argon2id hash)
 │──< portfolios        (heat_id, player_id UNIQUE) total_cash, reserved_cash
 │──< portfolio_holdings(heat_id, player_id, stock_id UNIQUE) total_quantity, reserved_quantity
 │──< leaderboard_snapshots (heat_id, player_id, net_worth, event_type, event_id, recorded_at)
 competitions ──< heats (heat_number UNIQUE per competition, status, started_at, ended_at)
 stocks (symbol UNIQUE) ──< heat_stock_prices (heat_id, stock_id UNIQUE)
 │                            reference_price=1000 (permanent), current_ltp, price_version
 transactions ──< transaction_reservations (CASH|SHARES, ACTIVE|RELEASED|CONSUMED)
 │   buyer_id, seller_id, dmat_id, stock_id, quantity, execution_price, total_amount,
 │   captured_ltp, captured_price_version, sequence_number, idempotency_key (UNIQUE per dmat),
 │   status, created_at/expires_at (+30s), buyer/seller_confirmed_at, executed_at,
 │   previous_ltp, updated_ltp
 │──< transaction_ledger (immutable; BUY/SELL/INITIAL_*/ADMIN_* entries with deltas)
 │──< player_confirmation_events (CONFIRMED|REJECTED, timestamp)
 admin_audit_logs (immutable; admin, action, entity, previous/new JSON, reason, heat, tx)
 admin_reauth_tokens (single-use, scoped, 5-min, hash only)
 counters (public-ID and transaction sequence allocation)
```

## 3. Financial rules (backend only)

- Initial per heat: cash ₹5,00,000 (free), 100 shares × 5 stocks, LTP = reference = ₹1,000.
  Initial net worth ₹10,00,000. Initialization is idempotent (existing portfolio ⇒ no-op).
- `available_cash = total_cash − reserved_cash`; `available_shares = total − reserved`.
- Market value = Σ qty × current LTP (per-heat price row). **Net worth = total_cash (incl.
  reserved) + market value.** **P&L = net worth − ₹10,00,000** (authoritative; no separate
  realised/unrealised double-counting — reference price stays ₹1,000 for attribution).
- After settlement, LTP := execution price and `price_version` increments.

## 4. Transaction state machine

```
                 both confirm (in sequence order, price version fresh)
PENDING ───────────────────────────────▶ EXECUTED ─▶ (cascade: later pending same-stock → INVALIDATED)
  │  ▲ one confirms            CONFIRMED_BY_BUYER / CONFIRMED_BY_SELLER
  │  └─────────────────────────▶ CONFIRMED_BY_BOTH ──(earlier same-stock pending blocks; retries
  │                                              when the earlier one terminates non-executed)
  ├─ either rejects ─▶ REJECTED        ├─ 30s elapse (backend sweeper) ─▶ EXPIRED
  ├─ DMAT cancels ───▶ CANCELLED       ├─ player frozen / heat stopped ─▶ CANCELLED
  └─ price version moved ─▶ INVALIDATED (also cascade after an execution / admin LTP change)
```

Reservation lifecycle: created ACTIVE at request creation (buyer cash, seller shares) →
CONSUMED on settlement, RELEASED on any terminal non-executed path. Terminal transitions are
final; completed transactions are never edited/deleted and have ledger rows.

### Concurrency (§8 of the spec)

- Every transaction captures `captured_ltp` + `captured_price_version` and a server
  `sequence_number` from a locked counter.
- Lock ordering everywhere: heat → heat_stock_price → portfolios (by player id) → holdings →
  transaction (`SELECT … FOR UPDATE` on PostgreSQL; SQLite serialises writers in dev).
- A later request can never overtake an earlier pending request for the same stock: if both
  players confirm the later one first it parks in `CONFIRMED_BY_BOTH`. When the earlier one
  executes, the later one is **invalidated** (its price context is stale) with reservations
  released and both sides notified — the DMAT must create a fresh request at the new price.
  If the earlier one rejects/expires/cancels, the parked request executes (version unchanged).
- Different stocks never block each other, but all reservations draw on the same
  portfolio/holding rows, so double-spending cash or shares is impossible.
- Idempotency: DMAT-supplied key unique per DMAT; retries return the original transaction.
- STOP TRADING locks the heat row and cancels all pending in the same DB transaction;
  settlement requires the heat to still be ACTIVE under the same ordering — nothing settles
  after shutdown.

## 5. Leaderboard & tie-breaking

Computed in SQL/Python on the backend from committed values, scoped per heat:
net worth ↓, then **earliest snapshot time at which that exact net worth was attained**
(snapshots are written for every holder of a stock whose LTP moves, both parties to a trade,
and every admin adjustment), then public ID for determinism.

## 6. AuthN/AuthZ

- Argon2id hashing; server-side sessions (hashed token, HttpOnly SameSite=Lax cookie, expiry),
  logout/refresh, role dependency on every endpoint.
- Players: **one active session** — a second login is rejected (409) until logout or admin
  session termination. Frozen players cannot log in or confirm; freezing cancels their pendings.
- Cookie-authenticated mutations require `X-Requested-With: XMLHttpRequest` (CSRF defence);
  Bearer tokens are accepted for non-browser clients.
- Login throttling: 8 failures / 5 min per identifier → 429 (in-process; move to Redis/shared
  store when scaling horizontally).
- Sensitive admin ops (cash/holding/LTP adjustments, freeze/unfreeze, password resets, DMAT
  status, session termination) require `POST /api/admin/reauth` after a normal admin login:
  the backend re-verifies the password and issues a **single-use, 5-minute token scoped to the
  exact operation** (`cash:{player}`, `ltp:{stock}`, `freeze:{player}`, …), consumed atomically.
  Every such action writes an immutable audit row (previous/new values + reason required).
- Adjustments that would drop total cash/qty below currently **reserved** amounts are rejected
  (409) rather than corrupting reservations; an admin LTP change invalidates that stock's
  pending requests explicitly (reservations released, parties notified).

## 7. Real-time events

Envelope `{id, type, occurred_at, payload}` over authenticated `/ws`. Types:
`STOCK_LTP_UPDATED, PORTFOLIO_UPDATED, CASH_BALANCE_UPDATED, TRANSACTION_CREATED,
TRANSACTION_CONFIRMATION_REQUIRED, TRANSACTION_CONFIRMED, TRANSACTION_REJECTED,
TRANSACTION_EXPIRED, TRANSACTION_EXECUTED, TRANSACTION_INVALIDATED, TRANSACTION_CANCELLED,
LEADERBOARD_UPDATED, PLAYER_STATUS_UPDATED, COMPETITION_STATUS_UPDATED`.
Events are notifications only — clients refetch REST state on (re)connect and never transact
over the socket. The frontend also polls as a fallback if a socket drops.

## 8. API summary

Auth: `POST /api/auth/login|logout|refresh`, `GET /api/auth/me`.
Player: `GET /api/player/profile|portfolio|stocks|pending-confirmations|transactions`,
`POST /api/player/transactions/{id}/confirm|reject`.
DMAT: `GET /api/dmat/stocks|me|transactions`, `POST /api/dmat/transactions/validate`,
`POST /api/dmat/transactions`, `POST /api/dmat/transactions/{id}/cancel`.
Admin: players CRUD+`freeze|unfreeze|reset-password|terminate-session`, DMATs
CRUD+`activate|deactivate|reset-password`, stocks CRUD, `GET /api/admin/leaderboard|transactions|audit-logs|overview|heats`,
`POST /api/admin/reauth`, `POST /api/admin/adjustments/cash|holdings|ltp`,
`POST /api/admin/heats`, `POST /api/admin/heats/{id}/initialize|start|stop`.
Full schemas are in OpenAPI at `/docs` when the backend runs standalone.

## 9. Ambiguity decisions (documented, reviewable)

1. Reservations are taken at creation (before confirmations) — this is what makes double-spend
   impossible; confirmations then gate settlement only.
2. `CONFIRMED_BY_BOTH` is an internal extension of the listed statuses for a fully-confirmed
   request blocked behind an earlier same-stock request (see §4).
3. Players created after a heat is initialized (but before it completes) receive the standard
   allocation for that heat immediately; creating players after a COMPLETED latest heat defers
   allocation to the next heat initialization.
4. Stock universe/config edits lock once any heat has started (`started_at` set), per spec.
5. Admin LTP adjustments are allowed in NOT_STARTED or ACTIVE heats (not COMPLETED).
6. Password reset and DMAT deactivation revoke the account's sessions.
7. Load testing (§19G of the spec) was **not** performed; concurrency is verified with
   deterministic interleaving tests plus DB constraints/locks. Run a load harness
   (e.g. k6) against your target hardware before claiming 1,000-player capacity.
