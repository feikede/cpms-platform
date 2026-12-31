from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, field_validator

TERMINAL = {"FILLED", "CANCELLED", "REJECTED", "EXPIRED"}


class OrderRequest(BaseModel):
    client_order_id: str
    product_id: str
    side: Literal["BUY", "SELL"]
    type: Literal["MARKET", "LIMIT_IOC"]
    quote_size: str | None = None
    base_size: str | None = None
    limit_price: str | None = None
    time_in_force_sec: int | None = None

    @field_validator("quote_size", "base_size", "limit_price")
    @classmethod
    def _dec(cls, v):
        if v is None:
            return v
        d = Decimal(v)
        if not d.is_finite() or d <= 0:
            raise ValueError("muss positive Dezimalzahl sein")
        return v

    @field_validator("client_order_id")
    @classmethod
    def _coid(cls, v):
        if not (1 <= len(v) <= 36):
            raise ValueError("client_order_id 1..36 Zeichen (Binance-Grenze)")
        return v


@dataclass
class Fill:
    fill_id: str
    exchange_trade_id: str | None
    ts: datetime | None
    ts_source: str
    base: Decimal
    price: Decimal
    quote: Decimal
    fee: Decimal
    fee_asset: str | None


@dataclass
class ExecResult:
    status: str
    exchange_order_id: str | None = None
    fills: list[Fill] = field(default_factory=list)
    reject_reason: str | None = None
    raw: list[tuple[str, str]] = field(default_factory=list)   # (endpoint, payload)


@dataclass
class ProductRules:
    product_id: str
    step_size: Decimal
    min_notional: Decimal
    max_notional: Decimal | None = None
    trading_enabled: bool = True
    tick_size: Decimal | None = None      # Preisraster (LIVE aus exchangeInfo)


class BackendRejected(Exception):
    """Fachliche Ablehnung -> HTTP 400, kein Retry."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


class BackendUnavailable(Exception):
    """Boerse nicht erreichbar, Order wurde sicher NICHT gesendet -> 503, Retry sinnvoll."""


class BackendUncertain(Exception):
    """Ausgang unbekannt (Timeout nach dem Senden). Order bleibt SUBMITTED und wird per GET geklaert."""
