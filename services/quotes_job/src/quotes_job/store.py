"""Schreibzugriff auf price_quote (nur quotes_job)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

INSERT = text(
    "INSERT INTO price_quote(symbol, minute, bid, ask, source, fetched_at) "
    "VALUES (:symbol, :minute, :bid, :ask, :source, :fetched_at) ON CONFLICT (symbol, minute) DO NOTHING")


def insert_rows(conn: Connection, rows: list[dict]) -> int:
    if not rows:
        return 0
    n = 0
    for r in rows:
        n += conn.execute(INSERT, r).rowcount or 0
    return n


def is_plausible(bid: Decimal, ask: Decimal) -> bool:
    return bid > 0 and ask >= bid


def log_run(engine: Engine, job: str, started: datetime, finished: datetime, ok: bool, rows: int,
            message: str = "") -> None:
    with engine.begin() as c:
        c.execute(text("INSERT INTO fetch_log(job, started_at, finished_at, ok, rows_written, message) "
                       "VALUES (:j, :s, :f, :ok, :n, :m)"),
                  {"j": job, "s": started, "f": finished, "ok": ok, "n": rows, "m": message[:2000]})
