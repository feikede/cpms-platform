"""Lueckenfueller (stuendlich) und Erst-Historie (180 Tage, min. 90).

Nachgefuellte Zeilen bekommen source='kline' mit dem Schlusskurs als bid und ask.
Sie dienen Trend und Volatilitaet; Stops und Limitpreise nutzen nur ticker-Zeilen.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Engine

from cpms_common.timeutil import floor_minute, utcnow

from .binance import BinancePublic
from .store import insert_rows, log_run

log = logging.getLogger(__name__)


def missing_minutes(engine: Engine, symbol: str, start: datetime, end: datetime) -> list[datetime]:
    sql = text("""
        SELECT gs AS minute FROM generate_series(:a, :b, interval '1 minute') gs
        WHERE NOT EXISTS (SELECT 1 FROM price_quote p WHERE p.symbol = :s AND p.minute = gs)
        ORDER BY gs""")
    with engine.connect() as c:
        return [r.minute for r in c.execute(sql, {"a": start, "b": end, "s": symbol})]


def _ranges(minutes: list[datetime]) -> list[tuple[datetime, datetime]]:
    """Fasst fehlende Minuten zu zusammenhaengenden Bereichen [start, end) zusammen."""
    out: list[tuple[datetime, datetime]] = []
    for m in minutes:
        if out and out[-1][1] == m:
            out[-1] = (out[-1][0], m + timedelta(minutes=1))
        else:
            out.append((m, m + timedelta(minutes=1)))
    return out


def fill_gaps(engine: Engine, api: BinancePublic, symbols: list[str], hours: int = 24,
              now: datetime | None = None) -> int:
    now = now or utcnow()
    end = floor_minute(now) - timedelta(minutes=2)   # laufende Minute dem Abruf ueberlassen
    start = end - timedelta(hours=hours)
    started = utcnow()
    total = 0
    for s in symbols:
        gaps = missing_minutes(engine, s, start, end)
        if not gaps:
            continue
        log.info("%s: %s fehlende Minuten", s, len(gaps))
        for a, b in _ranges(gaps):
            total += _load(engine, api, s, a, b)
    log_run(engine, "backfill", started, utcnow(), True, total)
    return total


def initial_history(engine: Engine, api: BinancePublic, symbols: list[str], days: int = 180,
                    min_days: int = 90, now: datetime | None = None) -> int:
    """Laedt die Historie fuer Symbole, deren aeltester Kurs juenger als min_days ist."""
    now = now or utcnow()
    total = 0
    for s in symbols:
        with engine.connect() as c:
            oldest = c.execute(text("SELECT min(minute) FROM price_quote WHERE symbol=:s"), {"s": s}).scalar()
        if oldest is not None and oldest <= now - timedelta(days=min_days):
            continue
        end = oldest or floor_minute(now)
        start = floor_minute(now) - timedelta(days=days)
        log.info("Historie %s von %s bis %s", s, start, end)
        total += _load(engine, api, s, start, end)
    return total


def _load(engine: Engine, api: BinancePublic, symbol: str, start: datetime, end: datetime) -> int:
    n = 0
    chunk = timedelta(days=1)
    cur = start
    while cur < end:
        nxt = min(cur + chunk, end)
        kl = api.klines_1m(symbol, cur, nxt)
        rows = [{"symbol": symbol, "minute": k.open_time, "bid": k.close, "ask": k.close,
                 "source": "kline", "fetched_at": utcnow()} for k in kl if k.close > 0]
        with engine.begin() as c:
            n += insert_rows(c, rows)
        cur = nxt
    return n
