"""Kleine DB-Hilfen fuer Zustand, Alerts und Positionsereignisse."""
from __future__ import annotations

import json
import logging
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection

log = logging.getLogger("cpms")


def _default(o):
    if isinstance(o, Decimal):
        return str(o)
    if hasattr(o, "isoformat"):
        return o.isoformat()
    raise TypeError(type(o))


def dumps(o) -> str:
    return json.dumps(o, default=_default)


def kv_get(conn: Connection, key: str, default=None):
    v = conn.execute(text("SELECT value FROM kv WHERE key=:k"), {"k": key}).scalar()
    return default if v is None else v


def kv_set(conn: Connection, key: str, value) -> None:
    conn.execute(text("INSERT INTO kv(key, value, updated_at) VALUES (:k, CAST(:v AS jsonb), now()) "
                      "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()"),
                 {"k": key, "v": dumps(value)})


def alert(conn: Connection, severity: str, code: str, message: str, context: dict | None = None,
          dedupe_key: str | None = None) -> None:
    """Alert anlegen. Mit dedupe_key nur, wenn kein unquittierter Alert mit gleichem Schluessel offen ist."""
    if dedupe_key:
        exists = conn.execute(text("SELECT 1 FROM alerts WHERE dedupe_key=:d AND NOT acknowledged"),
                              {"d": dedupe_key}).first()
        if exists:
            return
    log.log(logging.WARNING if severity in ("WARN", "ERROR", "CRITICAL") else logging.INFO,
            "ALERT %s %s: %s", severity, code, message)
    conn.execute(text("INSERT INTO alerts(severity, code, message, context, dedupe_key) "
                      "VALUES (:s, :c, :m, CAST(:x AS jsonb), :d)"),
                 {"s": severity, "c": code, "m": message, "x": dumps(context or {}), "d": dedupe_key})


def event(conn: Connection, position_id: int, event_type: str, payload: dict, source: str = "SYSTEM", ts=None) -> None:
    conn.execute(text("INSERT INTO position_events(position_id, ts, source, event_type, payload) "
                      "VALUES (:p, coalesce(:ts, now()), :s, :e, CAST(:x AS jsonb))"),
                 {"p": position_id, "ts": ts, "s": source, "e": event_type, "x": dumps(payload)})


def product_locks(conn: Connection) -> dict:
    return kv_get(conn, "product_locks", {}) or {}


def lock_product(conn: Connection, symbol: str, reason: str) -> None:
    locks = product_locks(conn)
    if symbol not in locks:
        locks[symbol] = reason
        kv_set(conn, "product_locks", locks)
        alert(conn, "ERROR", "PRODUCT_LOCKED", f"{symbol} fuer Kaeufe gesperrt: {reason}", {"symbol": symbol},
              dedupe_key=f"lock:{symbol}")
