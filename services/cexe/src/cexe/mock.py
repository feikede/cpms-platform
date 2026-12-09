"""MOCK-Modus: Handel gegen ein simuliertes Konto, ohne Verbindung zu Binance.

Regeln (Fachkonzept, Abschnitt CEXE MOCK):
- Preis = juengster ticker-Kurs der Kurs-DB; Kauf ask*(1+s), Verkauf bid*(1-s), s zufaellig 1..5 bps je Order.
- Kurs zu alt/fehlt -> 503 (wie nicht erreichbare Boerse).
- MARKET sofort FILLED mit einem Fill; LIMIT_IOC FILLED wenn Limit eingehalten, sonst EXPIRED ohne Fill.
- Gebuehr 0,075 % des Gegenwerts in BNB (Kurs BNBUSDC); fehlt BNB, 0,1 % im erhaltenen Asset.
- Pruefungen wie an Binance (Mindestgroesse, Mengenraster, Bestand).
- exchange_trade_id mit Praefix MOCK-; Rohdaten mit Kennzeichnung "mock": true.
MOCK-Fills duerfen NIE an tax_ledger (CPMS-Outbox nur bei LIVE, tax_ledger lehnt MOCK- ab).
"""
from __future__ import annotations

import json
import random
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection

from cpms_common.decimals import floor_to_step, fmt
from cpms_common.quotes import QuoteReader
from cpms_common.symbols import FEE_ASSET, QUOTE, base_of, product_to_binance

from .config import Settings
from .models import BackendRejected, BackendUnavailable, ExecResult, Fill, OrderRequest, ProductRules

Q8 = Decimal("0.00000001")


class MockBackend:
    mode = "MOCK"

    def __init__(self, settings: Settings, quotes: QuoteReader, clock=None):
        self.s = settings
        self.quotes = quotes
        self.rng = random.Random(settings.mock_seed)
        from cpms_common.timeutil import utcnow
        self.clock = clock or utcnow

    # --- Konto ---------------------------------------------------------------
    def init_balances(self, conn: Connection) -> None:
        if conn.execute(text("SELECT count(*) FROM mock_balances")).scalar() == 0:
            for a, v in self.s.mock_start_balances.items():
                conn.execute(text("INSERT INTO mock_balances(asset, amount) VALUES (:a, :v)"), {"a": a, "v": v})

    def _bal(self, conn: Connection, asset: str) -> Decimal:
        v = conn.execute(text("SELECT amount FROM mock_balances WHERE asset=:a FOR UPDATE"), {"a": asset}).scalar()
        return Decimal(v) if v is not None else Decimal(0)

    def _add(self, conn: Connection, asset: str, delta: Decimal) -> None:
        n = conn.execute(text("UPDATE mock_balances SET amount = amount + :d WHERE asset=:a"),
                         {"a": asset, "d": delta}).rowcount
        if not n:
            conn.execute(text("INSERT INTO mock_balances(asset, amount) VALUES (:a, :d)"), {"a": asset, "d": delta})

    def balances(self, conn: Connection) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
        rows = conn.execute(text("SELECT asset, amount FROM mock_balances ORDER BY asset")).all()
        bal = {r.asset: Decimal(r.amount) for r in rows}
        return bal, {a: Decimal(0) for a in bal}

    # --- Fehlerinjektion -------------------------------------------------------
    def maybe_fault_before(self) -> None:
        if self.s.mock_fault_503 and self.rng.random() < self.s.mock_fault_503:
            raise BackendUnavailable("MOCK: injizierter 503")

    def lose_response(self) -> bool:
        return bool(self.s.mock_fault_lost_response and self.rng.random() < self.s.mock_fault_lost_response)

    def fill_after(self) -> datetime | None:
        return self.clock() + timedelta(seconds=self.s.mock_delay_fill_sec) if self.s.mock_delay_fill_sec else None

    # --- Ausfuehrung -----------------------------------------------------------
    def _quote(self, product_id: str):
        q = self.quotes.latest(product_to_binance(product_id))
        if q is None:
            raise BackendUnavailable(f"MOCK: kein Kurs fuer {product_id}")
        ref = q.fetched_at or (q.minute + timedelta(seconds=59))
        if (self.clock() - ref).total_seconds() > self.s.mock_max_price_age_sec:
            raise BackendUnavailable(f"MOCK: Kurs fuer {product_id} zu alt ({q.minute})")
        return q

    def _slippage(self) -> Decimal:
        bps = self.rng.uniform(self.s.mock_slippage_min_bps, self.s.mock_slippage_max_bps)
        return Decimal(str(round(bps, 4))) / Decimal(10000)

    def execute(self, conn: Connection, req: OrderRequest, rules: ProductRules) -> ExecResult:
        if not rules.trading_enabled:
            raise BackendRejected("TRADING_DISABLED", req.product_id)
        q = self._quote(req.product_id)
        s = self._slippage()
        base_asset = base_of(req.product_id)
        if req.side == "BUY":
            price = (q.ask * (1 + s)).quantize(Q8)
            quote_size = Decimal(req.quote_size)
            ref_price = Decimal(req.limit_price) if req.type == "LIMIT_IOC" else price
            base = floor_to_step(quote_size / ref_price, rules.step_size)
        else:
            price = (q.bid * (1 - s)).quantize(Q8)
            base = floor_to_step(Decimal(req.base_size), rules.step_size)
        notional = (base * price).quantize(Q8)
        if base <= 0 or notional < rules.min_notional:
            raise BackendRejected("MIN_SIZE", f"Gegenwert {fmt(notional)} < {fmt(rules.min_notional)}")
        if rules.max_notional and notional > rules.max_notional:
            raise BackendRejected("MAX_SIZE", f"Gegenwert {fmt(notional)} > {fmt(rules.max_notional)}")
        if req.type == "LIMIT_IOC":
            lim = Decimal(req.limit_price)
            if (req.side == "BUY" and price > lim) or (req.side == "SELL" and price < lim):
                return self._result("EXPIRED", req, [], {"price": fmt(price), "limit": fmt(lim)})
        if req.side == "BUY":
            if self._bal(conn, QUOTE) < notional:
                raise BackendRejected("INSUFFICIENT_FUNDS", f"{QUOTE} reicht nicht fuer {fmt(notional)}")
        else:
            if self._bal(conn, base_asset) < Decimal(req.base_size):
                raise BackendRejected("INSUFFICIENT_FUNDS", f"{base_asset} reicht nicht")
        # Gebuehr
        fee_asset, fee = self._fee(conn, notional, base, req.side, base_asset)
        # Bestaende
        if req.side == "BUY":
            self._add(conn, QUOTE, -notional)
            self._add(conn, base_asset, base - (fee if fee_asset == base_asset else 0))
        else:
            self._add(conn, base_asset, -base)
            self._add(conn, QUOTE, notional - (fee if fee_asset == QUOTE else 0))
        if fee_asset == FEE_ASSET:
            self._add(conn, FEE_ASSET, -fee)
        seq = conn.execute(text("SELECT nextval('mock_trade_seq')")).scalar()
        fill = Fill(fill_id=str(uuid.uuid4()), exchange_trade_id=f"MOCK-{seq}", ts=self.clock(),
                    ts_source="EXCHANGE", base=base, price=price, quote=notional, fee=fee, fee_asset=fee_asset)
        return self._result("FILLED", req, [fill], {"slippage": fmt(s), "bid": fmt(q.bid), "ask": fmt(q.ask),
                                                     "quote_minute": q.minute.isoformat()})

    def _fee(self, conn, notional: Decimal, base: Decimal, side: str, base_asset: str) -> tuple[str, Decimal]:
        bnb = self.quotes.latest(f"{FEE_ASSET}{QUOTE}")
        if bnb is not None and bnb.mid > 0:
            fee_bnb = (notional * self.s.mock_fee_rate / bnb.mid).quantize(Q8)
            if self._bal(conn, FEE_ASSET) >= fee_bnb:
                return FEE_ASSET, fee_bnb
        if side == "BUY":
            return base_asset, (base * self.s.mock_fee_rate_no_bnb).quantize(Q8)
        return QUOTE, (notional * self.s.mock_fee_rate_no_bnb).quantize(Q8)

    def _result(self, status: str, req: OrderRequest, fills: list[Fill], info: dict) -> ExecResult:
        xid = f"MOCK-ORD-{uuid.uuid4().hex[:12]}"
        raw = json.dumps({"mock": True, "status": status, "orderId": xid, "request": req.model_dump(exclude_none=True),
                          "fills": [{"tradeId": f.exchange_trade_id, "price": fmt(f.price), "qty": fmt(f.base),
                                     "quoteQty": fmt(f.quote), "commission": fmt(f.fee),
                                     "commissionAsset": f.fee_asset, "time": f.ts.isoformat()} for f in fills],
                          "info": info}, sort_keys=True)
        return ExecResult(status=status, exchange_order_id=xid, fills=fills, raw=[("MOCK /order", raw)])

    def ready(self) -> tuple[bool, list[str]]:
        try:
            q = self.quotes.latest("BTCUSDC")
        except Exception as e:  # noqa: BLE001
            return False, [f"Kurs-DB nicht erreichbar: {e}"]
        if q is None:
            return False, ["keine Kurse in der Kurs-DB"]
        age = (self.clock() - (q.fetched_at or q.minute)).total_seconds()
        if age > self.s.mock_max_price_age_sec:
            return False, [f"Kurse zu alt ({int(age)} s)"]
        return True, []
