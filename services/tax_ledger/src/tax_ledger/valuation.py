"""EUR-Bewertung aus der Kursdatenbank (zeitpunktbezogen, Minutenkurse von Binance).

price_eur(X) = X/USDC-Mid / EUR/USDC-Mid; USDC = 1 / EURUSDC; EUR = 1. USDC wird nicht pauschal USD gleichgesetzt.
Der verwendete Kurs wird gespeichert (MarketValuation), damit spaeter keine API-Abfragen noetig sind (NFR-12).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from cpms_common.quotes import QuoteReader

MAX_AGE = timedelta(minutes=10)


@dataclass
class Valuation:
    asset: str
    valuation_timestamp: datetime
    price_eur: Decimal | None
    price_source: str
    conversion_path: str
    valuation_method: str
    source_timestamp: datetime | None
    raw_rate: str | None


class Valuer:
    def __init__(self, quotes: QuoteReader | None):
        self.quotes = quotes

    def _mid(self, symbol: str, at: datetime):
        if self.quotes is None:
            return None
        q = self.quotes.latest(symbol, source=None, at=at)
        if q is None or at - q.minute > MAX_AGE:
            return None
        return q

    def price_eur(self, asset: str, at: datetime) -> Valuation:
        if asset == "EUR":
            return Valuation(asset, at, Decimal(1), "FIAT", "EUR", "FIAT", at, "1")
        eur = self._mid("EURUSDC", at)
        if eur is None:
            return Valuation(asset, at, None, "binance-minute", f"{asset}/USDC/EUR", "POINT_IN_TIME", None, None)
        if asset == "USDC":
            return Valuation(asset, at, Decimal(1) / eur.mid, "binance-minute", "USDC/EUR via EURUSDC", "POINT_IN_TIME",
                             eur.minute, f"EURUSDC={eur.mid}")
        x = self._mid(f"{asset}USDC", at)
        if x is None:
            return Valuation(asset, at, None, "binance-minute", f"{asset}/USDC/EUR", "POINT_IN_TIME", None, None)
        return Valuation(asset, at, x.mid / eur.mid, "binance-minute", f"{asset}USDC / EURUSDC", "POINT_IN_TIME",
                         min(x.minute, eur.minute), f"{asset}USDC={x.mid};EURUSDC={eur.mid}")
