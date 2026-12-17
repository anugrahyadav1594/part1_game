"""In-process WebSocket connection registry.

Single-instance deployments use this directly. For multiple backend instances,
replace broadcast/send_to with a Redis pub/sub fan-out while keeping the same
event envelope; the database remains authoritative either way.
"""
import asyncio, itertools, json
from datetime import datetime, timezone
from fastapi import WebSocket


def _json_default(o):
    from decimal import Decimal
    if isinstance(o, Decimal):
        return str(o)
    if isinstance(o, datetime):
        return o.isoformat()
    return str(o)


class ConnectionManager:
    def __init__(self):
        self.connections: dict[int, set[WebSocket]] = {}
        self._counter = itertools.count(1)
        self._lock = asyncio.Lock()

    async def register(self, user_id: int, ws: WebSocket):
        async with self._lock:
            self.connections.setdefault(user_id, set()).add(ws)

    async def unregister(self, user_id: int, ws: WebSocket):
        async with self._lock:
            s = self.connections.get(user_id)
            if s:
                s.discard(ws)
                if not s:
                    self.connections.pop(user_id, None)

    def envelope(self, event_type: str, payload: dict) -> dict:
        return {"id": next(self._counter), "type": event_type,
                "occurred_at": datetime.now(timezone.utc).isoformat(), "payload": payload}

    async def send_to(self, user_ids, event_type: str, payload: dict):
        env = self.envelope(event_type, payload)
        text = json.dumps(env, default=_json_default)
        targets = []
        for uid in set(user_ids or []):
            targets.extend(self.connections.get(uid, set()))
        for ws in targets:
            try:
                await ws.send_text(text)
            except Exception:
                pass

    async def broadcast(self, event_type: str, payload: dict, exclude_user_ids=()):
        env = self.envelope(event_type, payload)
        text = json.dumps(env, default=_json_default)
        targets = []
        for uid, socks in list(self.connections.items()):
            if uid in (exclude_user_ids or ()):
                continue
            targets.extend(socks)
        for ws in targets:
            try:
                await ws.send_text(text)
            except Exception:
                pass


manager = ConnectionManager()


class EventCollector:
    """Collect events inside a DB transaction; broadcast after commit."""

    def __init__(self):
        self.items: list[tuple[list[int] | None, str, dict]] = []  # (user_ids|None=broadcast, type, payload)
        self.committed = False  # set when a service commits internally before raising

    def emit(self, event_type: str, payload: dict, user_ids=None):
        self.items.append((list(user_ids) if user_ids is not None else None, event_type, payload))

    async def flush(self):
        for user_ids, etype, payload in self.items:
            if user_ids is None:
                await manager.broadcast(etype, payload)
            else:
                await manager.send_to(user_ids, etype, payload)
        self.items.clear()
