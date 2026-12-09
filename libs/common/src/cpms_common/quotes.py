"""Lesender Zugriff auf die Kursdatenbank quotes (Tabelle price_quote).

Wird von CPMS, CSIG, CEXE (MOCK) und tax_ledger genutzt. Schreiben darf nur quotes_job.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Engine


@dataclass(frozen=True)
class Quote:
    symbol: str
    minute: datetime
    bid: Decimal
    ask: Decimal
    source: str
    fetched_at: datetime | None = None

    @property
    def mid(self) -> Decimal:
        return (self.bid + self.ask) / 2

    @property
    def spread_pct(self) -> Decimal:
        return (self.ask - self.bid) / self.mid * 100 if self.mid > 0 else Decimal(0)


def _row(r) -> Quote:
    return Quote(r.symbol, r.minute, Decimal(r.bid), Decimal(r.ask), r.source,
                 getattr(r, "fetched_at", None))


class QuoteReader:
    def __init__(self, engine: Engine):
        self.engine = engine

    def latest(self, symbol: str, *, source: str | None = "ticker",
               at: datetime | None = None) -> Quote | None:
        sql = "SELECT symbol, minute, bid, ask, source, fetched_at FROM price_quote WHERE symbol=:s"
        params: dict = {"s": symbol}
        if source:
            sql += " AND source=:src"
            params["src"] = source
        if at is not None:
            sql += " AND minute <= :at"
            params["at"] = at
        sql += " ORDER BY minute DESC LIMIT 1"
        with self.engine.connect() as c:
            r = c.execute(text(sql), params).first()
        return _row(r) if r else None

    def latest_many(self, symbols: list[str], *, at: datetime | None = None) -> dict[str, Quote]:
        return {s: q for s in symbols if (q := self.latest(s, at=at)) is not None}

    def minutes(self, symbol: str, start: datetime, end: datetime, *,
                source: str | None = None) -> list[Quote]:
        sql = ("SELECT symbol, minute, bid, ask, source, fetched_at FROM price_quote "
               "WHERE symbol=:s AND minute > :a AND minute <= :b")
        params: dict = {"s": symbol, "a": start, "b": end}
        if source:
            sql += " AND source=:src"
            params["src"] = source
        sql += " ORDER BY minute"
        with self.engine.connect() as c:
            return [_row(r) for r in c.execute(text(sql), params)]

    def hourly_closes(self, symbol: str, end: datetime, hours: int) -> list[tuple[datetime, Decimal]]:
        """Schlusskurs (Mitte des letzten Minutenwerts) je VOLLER Stunde vor `end`.

        Liefert Paare (Stundenbeginn, Mid). Fehlende Stunden fehlen in der Liste (keine Interpolation).
        """
        end_hour = end.replace(minute=0, second=0, microsecond=0)
        start = end_hour - timedelta(hours=hours)
        sql = ("SELECT DISTINCT ON (date_trunc('hour', minute)) date_trunc('hour', minute) AS h, bid, ask "
               "FROM price_quote WHERE symbol=:s AND minute >= :a AND minute < :b "
               "ORDER BY date_trunc('hour', minute), minute DESC")
        with self.engine.connect() as c:
            rows = c.execute(text(sql), {"s": symbol, "a": start, "b": end_hour}).all()
        return [(r.h, (Decimal(r.bid) + Decimal(r.ask)) / 2) for r in rows]

    def spreads(self, symbol: str, start: datetime, end: datetime) -> list[Decimal]:
        """Relative Spreads (ask-bid)/mid der ticker-Zeilen im Zeitraum."""
        return [q.spread_pct for q in self.minutes(symbol, start, end, source="ticker")]
