"""Oeffentliche Binance-Marktdaten (kein API-Key noetig)."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import httpx

from cpms_common.timeutil import from_ms, ms

log = logging.getLogger(__name__)
DEFAULT_BASE_URL = "https://api.binance.com"


@dataclass(frozen=True)
class BookTicker:
    symbol: str
    bid: Decimal
    ask: Decimal


@dataclass(frozen=True)
class Kline:
    open_time: datetime
    close: Decimal


class BinancePublic:
    def __init__(self, client: httpx.Client | None = None, base_url: str = DEFAULT_BASE_URL):
        self.client = client or httpx.Client(timeout=10)
        self.base_url = base_url.rstrip("/")

    def book_tickers(self, symbols: list[str]) -> list[BookTicker]:
        """Ein Aufruf fuer alle Symbole. Ist ein Symbol ungueltig, lehnt Binance den ganzen Aufruf ab;
        dann wird je Symbol einzeln abgefragt, damit ein falsches Symbol nicht alle Kurse verhindert."""
        url = f"{self.base_url}/api/v3/ticker/bookTicker"
        r = self.client.get(url, params={"symbols": json.dumps(symbols, separators=(",", ":"))})
        if r.status_code == 400 and len(symbols) > 1:
            log.warning("bookTicker 400 fuer Sammelabruf (%s), frage einzeln ab", r.text[:200])
            out: list[BookTicker] = []
            for s in symbols:
                rr = self.client.get(url, params={"symbol": s})
                if rr.status_code == 200:
                    out.append(self._parse(rr.json()))
                else:
                    log.error("bookTicker %s: %s %s", s, rr.status_code, rr.text[:200])
            return out
        r.raise_for_status()
        return [self._parse(x) for x in r.json()]

    @staticmethod
    def _parse(x: dict) -> BookTicker:
        # Binance liefert Strings -> direkt Decimal, nie ueber float
        return BookTicker(x["symbol"], Decimal(x["bidPrice"]), Decimal(x["askPrice"]))

    def klines_1m(self, symbol: str, start: datetime, end: datetime) -> list[Kline]:
        """Minutenkerzen [start, end). Paginiert in 1000er-Bloecken."""
        out: list[Kline] = []
        cur = ms(start)
        end_ms = ms(end)
        while cur < end_ms:
            r = self.client.get(f"{self.base_url}/api/v3/klines", params={
                "symbol": symbol, "interval": "1m", "startTime": cur, "endTime": end_ms - 1, "limit": 1000})
            r.raise_for_status()
            rows = r.json()
            if not rows:
                break
            for k in rows:
                out.append(Kline(from_ms(int(k[0])), Decimal(k[4])))
            cur = int(rows[-1][0]) + 60_000
        return out
