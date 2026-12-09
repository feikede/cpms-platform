"""Testhilfen (nur fuer pytest, nicht im Betrieb verwenden)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine

from .db import make_engine
from .migrate import apply_migrations

REPO = Path(__file__).resolve().parents[4]
QUOTES_MIGRATIONS = REPO / "services" / "quotes_job" / "migrations"


def quotes_engine(url: str) -> Engine:
    eng = make_engine(url)
    apply_migrations(eng, QUOTES_MIGRATIONS)
    return eng


def put_quote(engine: Engine, symbol: str, minute: datetime, bid, ask=None, source: str = "ticker",
              fetched_at: datetime | None = None) -> None:
    bid = Decimal(str(bid))
    ask = Decimal(str(ask)) if ask is not None else bid
    with engine.begin() as c:
        c.execute(text("INSERT INTO price_quote(symbol, minute, bid, ask, source, fetched_at) "
                       "VALUES (:s,:m,:b,:a,:src,:f) ON CONFLICT (symbol, minute) DO UPDATE "
                       "SET bid=EXCLUDED.bid, ask=EXCLUDED.ask, source=EXCLUDED.source, fetched_at=EXCLUDED.fetched_at"),
                  {"s": symbol, "m": minute, "b": bid, "a": ask, "src": source, "f": fetched_at or minute})


def put_quotes_bulk(engine: Engine, rows: list[tuple]) -> None:
    """rows: (symbol, minute, bid, ask, source)"""
    with engine.begin() as c:
        c.exec_driver_sql("CREATE TEMP TABLE _q (LIKE price_quote INCLUDING DEFAULTS) ON COMMIT DROP")
        raw = c.connection.dbapi_connection
        with raw.cursor() as cur:
            with cur.copy("COPY _q (symbol, minute, bid, ask, source, fetched_at) FROM STDIN") as cp:
                for s, m, b, a, src in rows:
                    cp.write_row((s, m, str(b), str(a), src, m))
        c.exec_driver_sql("INSERT INTO price_quote SELECT * FROM _q ON CONFLICT DO NOTHING")
