"""Order-Lebenszyklus mit CEXE (Fachkonzept "Order-Lebenszyklus mit CEXE").

- client_order_id deterministisch (UUIDv5), vor dem ersten Senden gespeichert -> kein Doppelkauf nach Absturz.
- 200: Fills buchen (auch bei EXPIRED/CANCELLED), 400: kein Retry, 5xx: Retry mit derselben ID und Backoff,
  Timeout: UNKNOWN und Klaerung nur per GET. Nur GET 404 erlaubt erneutes Senden (mit derselben ID).
- Positionen werden ausschliesslich aus Fills gebucht, jeder Fill genau einmal (fill_id).
"""
from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from cpms_common.decimals import floor_to_step, fmt
from cpms_common.quotes import QuoteReader
from cpms_common.symbols import FEE_ASSET, QUOTE, to_binance, to_product
from cpms_common.timeutil import iso, parse_iso

from .. import repo
from ..params import RiskParams, load_params
from ..risk.market import sigma_per_bar
from ..settings import Settings
from ..stops import engine as stops
from .cexe_client import CexeClient, CexeResponse, CexeTimeout, CexeUnreachable

log = logging.getLogger("cpms.orders")
NS = uuid.UUID("6c1f7c1e-8c55-4c0e-9a51-0d7c6b1f2a10")
TERMINAL = {"FILLED", "CANCELLED", "REJECTED", "EXPIRED"}
CONFIG_ERRORS = {"MIN_SIZE", "MAX_SIZE", "UNKNOWN_PRODUCT", "TRADING_DISABLED"}


def client_order_id(key: str) -> str:
    return str(uuid.uuid5(NS, key))


@dataclass
class ProductInfo:
    step_size: Decimal
    min_notional: Decimal


DEFAULT_PRODUCTS = {"BTC": ProductInfo(Decimal("0.00001"), Decimal("5")),
                    "ETH": ProductInfo(Decimal("0.0001"), Decimal("5")),
                    "SOL": ProductInfo(Decimal("0.001"), Decimal("5"))}


class OrderManager:
    def __init__(self, engine: Engine, cexe: CexeClient, quotes: QuoteReader, settings: Settings,
                 clock: Callable[[], datetime]):
        self.engine = engine
        self.cexe = cexe
        self.quotes = quotes
        self.s = settings
        self.clock = clock
        self.products: dict[str, ProductInfo] = dict(DEFAULT_PRODUCTS)

    # --- Produkte / Modus ---------------------------------------------------------------
    def load_cexe_config(self) -> None:
        try:
            r = self.cexe.config()
        except (CexeTimeout, CexeUnreachable) as e:
            log.warning("CEXE /config nicht erreichbar: %s", e)
            return
        if r.status_code != 200:
            return
        for pid, v in (r.body.get("products") or {}).items():
            base = pid.split("-")[0]
            self.products[base] = ProductInfo(Decimal(v["step_size"]), Decimal(v["min_notional"]))
        with self.engine.begin() as c:
            repo.kv_set(c, "cexe_mode", r.body.get("mode"))

    def product(self, symbol: str) -> ProductInfo:
        return self.products.get(symbol, ProductInfo(Decimal("0.00000001"), Decimal("5")))

    # --- Anlegen und Senden ---------------------------------------------------------------
    def create(self, conn: Connection, *, key: str, position_id: int, symbol: str, side: str, order_type: str,
               intent: str, signal_id: str | None = None, quote: Decimal | None = None, base: Decimal | None = None,
               limit: Decimal | None = None, tif: int | None = None, exit_reason: str | None = None) -> int:
        coid = client_order_id(key)
        row = conn.execute(text(
            "INSERT INTO orders(client_order_id, position_id, signal_id, symbol, side, order_type, intent, exit_reason, "
            "requested_quote, requested_base, limit_price, time_in_force_sec, status, next_attempt_at) "
            "VALUES (:c,:p,:sid,:sym,:side,:t,:i,:er,:q,:b,:l,:tif,'NEW', :now) "
            "ON CONFLICT (client_order_id) DO NOTHING RETURNING id"),
            {"c": coid, "p": position_id, "sid": signal_id, "sym": symbol, "side": side, "t": order_type, "i": intent,
             "er": exit_reason, "q": quote, "b": base, "l": limit, "tif": tif, "now": self.clock()}).first()
        if row is None:
            return conn.execute(text("SELECT id FROM orders WHERE client_order_id=:c"), {"c": coid}).scalar()
        return row.id

    def _request_body(self, o) -> dict:
        body = {"client_order_id": o.client_order_id, "product_id": to_product(o.symbol), "side": o.side,
                "type": o.order_type}
        if o.requested_quote is not None:
            body["quote_size"] = fmt(o.requested_quote)
        if o.requested_base is not None:
            body["base_size"] = fmt(o.requested_base)
        if o.limit_price is not None:
            body["limit_price"] = fmt(o.limit_price)
        if o.time_in_force_sec:
            body["time_in_force_sec"] = o.time_in_force_sec
        return body

    def send(self, order_id: int) -> None:
        with self.engine.begin() as c:
            o = c.execute(text("SELECT * FROM orders WHERE id=:i FOR UPDATE"), {"i": order_id}).first()
            if o is None or o.finalized or o.status not in ("NEW",):
                return
            c.execute(text("UPDATE orders SET attempts=attempts+1, sent_at=:n, updated_at=:n WHERE id=:i"),
                      {"i": order_id, "n": self.clock()})
        try:
            r = self.cexe.submit(self._request_body(o))
        except CexeTimeout as e:
            self._set(order_id, status="UNKNOWN", last_error=f"timeout: {e}")
            return
        except CexeUnreachable as e:
            self._retry_later(order_id, f"unreachable: {e}")
            return
        self._handle_post(order_id, r)

    def _handle_post(self, order_id: int, r: CexeResponse) -> None:
        if r.status_code == 200:
            with self.engine.begin() as c:
                self.apply_status(c, order_id, r.body)
            return
        if 500 <= r.status_code < 600:
            self._retry_later(order_id, f"{r.status_code}: {r.body.get('error')}")
            return
        reason = r.reject_reason or "VALIDATION_ERROR"
        with self.engine.begin() as c:
            o = c.execute(text("SELECT * FROM orders WHERE id=:i FOR UPDATE"), {"i": order_id}).first()
            if reason == "DUPLICATE_CLIENT_ORDER_ID":
                self._set_c(c, order_id, status="UNKNOWN", last_error="DUPLICATE_CLIENT_ORDER_ID")
                repo.alert(c, "ERROR", "DUPLICATE_CLIENT_ORDER_ID", f"Order {o.client_order_id}: gleiche ID, "
                           "anderer Inhalt - Klaerung per GET", {"client_order_id": o.client_order_id})
                return
            if r.status_code != 400:
                repo.alert(c, "ERROR", "CEXE_UNEXPECTED_STATUS", f"CEXE antwortete {r.status_code}",
                           {"client_order_id": o.client_order_id, "body": r.body})
            if reason == "INSUFFICIENT_FUNDS":
                repo.kv_set(c, "reconcile_requested", True)
            if reason in CONFIG_ERRORS:
                repo.lock_product(c, o.symbol, f"CEXE {reason}")
            self._set_c(c, order_id, status="REJECTED", reject_reason=reason, last_error=str(r.body.get("error")))
            self.finalize(c, order_id)

    def _retry_later(self, order_id: int, err: str) -> None:
        with self.engine.begin() as c:
            o = c.execute(text("SELECT * FROM orders WHERE id=:i FOR UPDATE"), {"i": order_id}).first()
            backoff = self.s.retry_backoff_sec
            if o.attempts < len(backoff):
                delay = backoff[o.attempts - 1] if o.attempts > 0 else backoff[0]
                self._set_c(c, order_id, status="NEW", last_error=err,
                            next_attempt_at=self.clock() + timedelta(seconds=delay))
            else:
                # nicht einfach aufgeben: per GET klaeren, ob CEXE die Order doch kennt
                self._set_c(c, order_id, status="UNKNOWN", last_error=f"{err} (nach {o.attempts} Versuchen)")

    # --- Abfragen -----------------------------------------------------------------------
    def poll_open(self) -> None:
        with self.engine.connect() as c:
            rows = c.execute(text("SELECT * FROM orders WHERE NOT finalized ORDER BY id")).all()
        now = self.clock()
        for o in rows:
            try:
                if o.status in TERMINAL:
                    with self.engine.begin() as c:
                        self.finalize(c, o.id)
                elif o.status == "NEW":
                    if o.next_attempt_at is None or o.next_attempt_at <= now:
                        self.send(o.id)
                elif o.status == "UNKNOWN":
                    self._clarify(o)
                else:
                    self._poll(o)
            except (CexeTimeout, CexeUnreachable) as e:
                log.warning("Order %s: CEXE nicht erreichbar (%s)", o.client_order_id, e)

    def _clarify(self, o) -> None:
        r = self.cexe.get(o.client_order_id)
        if r.status_code == 200:
            with self.engine.begin() as c:
                self.apply_status(c, o.id, r.body)
            return
        if r.status_code == 404:
            with self.engine.begin() as c:
                if o.intent in ("ENTRY", "TOPUP") and self._signal_expired(c, o):
                    self._set_c(c, o.id, status="CANCELLED", last_error="nie entstanden, Signal abgelaufen")
                    self.finalize(c, o.id)
                else:
                    self._set_c(c, o.id, status="NEW", next_attempt_at=self.clock())   # sicher: gleiche ID
            return
        with self.engine.begin() as c:
            if o.sent_at and (self.clock() - o.sent_at).total_seconds() > self.s.max_unknown_sec:
                repo.alert(c, "ERROR", "ORDER_UNKNOWN", f"Order {o.client_order_id} seit > 5 min ungeklaert",
                           {"client_order_id": o.client_order_id}, dedupe_key=f"unknown:{o.client_order_id}")

    def _signal_expired(self, c: Connection, o) -> bool:
        if not o.signal_id:
            return False
        s = c.execute(text("SELECT signal_ts, ttl_sec FROM signals WHERE signal_id=:s"), {"s": o.signal_id}).first()
        if s is None:
            return True
        p = load_params(c)
        max_age = min(p.max_signal_age_s, s.ttl_sec) if s.ttl_sec else p.max_signal_age_s
        return (self.clock() - s.signal_ts).total_seconds() > max_age

    def _poll(self, o) -> None:
        now = self.clock()
        r = self.cexe.get(o.client_order_id)
        if r.status_code == 200:
            with self.engine.begin() as c:
                self.apply_status(c, o.id, r.body)
            if r.body.get("status") in TERMINAL:
                return
        limit = (o.time_in_force_sec or 0) + self.s.ioc_buffer_sec if o.order_type == "LIMIT_IOC" \
            else self.s.market_order_timeout_sec
        if o.sent_at and (now - o.sent_at).total_seconds() > limit:
            self.cexe.cancel(o.client_order_id)
            r = self.cexe.get(o.client_order_id)
            if r.status_code == 200:
                with self.engine.begin() as c:
                    self.apply_status(c, o.id, r.body)

    # --- Status uebernehmen und Fills buchen --------------------------------------------
    def apply_status(self, c: Connection, order_id: int, body: dict) -> None:
        o = c.execute(text("SELECT * FROM orders WHERE id=:i FOR UPDATE"), {"i": order_id}).first()
        for f in body.get("fills") or []:
            self.book_fill(c, o, f)
        status = body.get("status", "UNKNOWN")
        if status == "PENDING":
            status = "SUBMITTED"
        filled_base = Decimal(body.get("filled_base") or "0")
        booked = c.execute(text("SELECT coalesce(sum(base),0) FROM fills WHERE order_id=:i"), {"i": order_id}).scalar()
        if Decimal(booked) != filled_base and status in TERMINAL:
            repo.alert(c, "ERROR", "FILL_MISMATCH", f"Order {o.client_order_id}: Summe Fills {booked} != "
                       f"filled_base {filled_base}", {"client_order_id": o.client_order_id})
        self._set_c(c, order_id, status=status, exchange_order_id=body.get("exchange_order_id"),
                    filled_base=filled_base, filled_quote=Decimal(body.get("filled_quote") or "0"),
                    avg_fill_price=Decimal(body["avg_fill_price"]) if body.get("avg_fill_price") else None,
                    fees=Decimal(body.get("fees") or "0"), reject_reason=body.get("reject_reason"))
        if status in TERMINAL:
            self.finalize(c, order_id)

    def _fee_usdc(self, fee: Decimal, fee_asset: str | None, price: Decimal, symbol: str, ts: datetime) -> Decimal:
        if fee == 0 or fee_asset is None:
            return Decimal(0)
        if fee_asset == QUOTE:
            return fee
        if fee_asset == symbol:
            return fee * price
        q = self.quotes.latest(to_binance(fee_asset), source=None, at=ts)
        return fee * q.mid if q else Decimal(0)

    def book_fill(self, c: Connection, o, f: dict) -> bool:
        ts = parse_iso(f["ts"]) if f.get("ts") else self.clock()
        base, price = Decimal(f["base"]), Decimal(f["price"])
        quote = Decimal(f["quote"]) if f.get("quote") else base * price
        fee = Decimal(f.get("fee") or "0")
        fee_asset = f.get("fee_asset")
        fee_usdc = self._fee_usdc(fee, fee_asset, price, o.symbol, ts)
        ins = c.execute(text(
            "INSERT INTO fills(fill_id, order_id, exchange_trade_id, ts, ts_source, base, price, quote, fee, fee_asset, "
            "fee_usdc, booked_at) VALUES (:id,:o,:x,:ts,:tss,:b,:p,:q,:f,:fa,:fu,:ba) ON CONFLICT (fill_id) DO NOTHING RETURNING fill_id"),
            {"id": f["fill_id"], "o": o.id, "x": f.get("exchange_trade_id"), "ts": ts, "tss": f.get("ts_source"),
             "b": base, "p": price, "q": quote, "f": fee, "fa": fee_asset, "fu": fee_usdc, "ba": self.clock()}).first()
        if ins is None:
            return False      # bereits gebucht
        pos = c.execute(text("SELECT * FROM positions WHERE id=:p FOR UPDATE"), {"p": o.position_id}).first()
        acct = repo.kv_get(c, "account", {"balances": {}, "holds": {}})
        bal = {k: Decimal(v) for k, v in (acct.get("balances") or {}).items()}
        if fee_asset is None:
            repo.alert(c, "WARN", "FEE_ASSET_MISSING", f"Fill {f['fill_id']} ohne fee_asset", {"fill_id": f["fill_id"]})
        if o.side == "BUY":
            got = base - (fee if fee_asset == o.symbol else 0)
            cost_add = quote + (0 if fee_asset == o.symbol else fee_usdc)
            c.execute(text("UPDATE positions SET qty=qty+:q, cost_usdc=cost_usdc+:cost, fees_usdc=fees_usdc+:fu, "
                           "avg_entry_price=(cost_usdc+:cost)/NULLIF(qty+:q,0), updated_at=now() WHERE id=:p"),
                      {"q": got, "cost": cost_add, "fu": fee_usdc, "p": pos.id})
            bal[QUOTE] = bal.get(QUOTE, Decimal(0)) - quote - (fee if fee_asset == QUOTE else 0)
            bal[o.symbol] = bal.get(o.symbol, Decimal(0)) + got
        else:
            qty_before = Decimal(pos.qty)
            share = min(Decimal(1), base / qty_before) if qty_before > 0 else Decimal(1)
            released = Decimal(pos.cost_usdc) * share
            proceeds = quote - fee_usdc
            c.execute(text("UPDATE positions SET qty=greatest(qty-:b,0), cost_usdc=greatest(cost_usdc-:rel,0), "
                           "realized_pnl=realized_pnl+:pnl, fees_usdc=fees_usdc+:fu, updated_at=now() WHERE id=:p"),
                      {"b": base, "rel": released, "pnl": proceeds - released, "fu": fee_usdc, "p": pos.id})
            bal[QUOTE] = bal.get(QUOTE, Decimal(0)) + quote - (fee if fee_asset == QUOTE else 0)
            bal[o.symbol] = bal.get(o.symbol, Decimal(0)) - base
        if fee_asset == FEE_ASSET:
            bal[FEE_ASSET] = bal.get(FEE_ASSET, Decimal(0)) - fee
        acct["balances"] = {k: str(v) for k, v in bal.items()}
        repo.kv_set(c, "account", acct)
        self._enqueue_tax(c, o, f, ts, base, price, quote, fee, fee_asset)
        return True

    def _enqueue_tax(self, c: Connection, o, f: dict, ts, base, price, quote, fee, fee_asset) -> None:
        """Postausgang an tax_ledger - NUR im LIVE-Modus. MOCK-Fills gehen nie an tax_ledger (feste Regel)."""
        if repo.kv_get(c, "cexe_mode") != "LIVE":
            return
        trade_id = f.get("exchange_trade_id") or ""
        if not trade_id or trade_id.startswith("MOCK-"):
            return
        payload = {
            "exchange": self.s.exchange, "account_id": self.s.account_id, "trade_id": trade_id,
            "order_id": o.exchange_order_id, "client_order_id": o.client_order_id, "executed_at": iso(ts),
            "ts_source": f.get("ts_source"), "symbol": to_binance(o.symbol), "base_asset": o.symbol,
            "quote_asset": QUOTE, "side": o.side, "base_quantity": fmt(base), "execution_price": fmt(price),
            "quote_quantity": fmt(quote), "fee_asset": fee_asset, "fee_quantity": fmt(fee), "source": "CPMS",
        }
        c.execute(text("INSERT INTO outbox(kind, dedupe_key, payload) VALUES ('TRADE_EXECUTION', :k, CAST(:p AS jsonb)) "
                       "ON CONFLICT (dedupe_key) DO NOTHING"),
                  {"k": f"{self.s.exchange}:{trade_id}", "p": repo.dumps(payload)})

    # --- Abschluss einer Order -------------------------------------------------------------
    def finalize(self, c: Connection, order_id: int) -> None:
        o = c.execute(text("SELECT * FROM orders WHERE id=:i FOR UPDATE"), {"i": order_id}).first()
        if o.finalized:
            return
        c.execute(text("UPDATE orders SET finalized=true, updated_at=now() WHERE id=:i"), {"i": order_id})
        pos = c.execute(text("SELECT * FROM positions WHERE id=:p FOR UPDATE"), {"p": o.position_id}).first()
        now = self.clock()
        if o.intent == "ENTRY":
            self._finalize_entry(c, o, pos, now)
        elif o.intent == "TOPUP":
            self._finalize_topup(c, o, pos, now)
        else:
            self._finalize_exit(c, o, pos, now)

    def _market(self, c: Connection, symbol: str) -> tuple[Decimal | None, Decimal | None]:
        m = repo.kv_get(c, "market", {}) or {}
        T = Decimal(m["T"]) if m.get("T") is not None else None
        S = (m.get("S") or {}).get(symbol)
        return T, (Decimal(S) if S is not None else None)

    def _finalize_entry(self, c: Connection, o, pos, now: datetime) -> None:
        qty = Decimal(pos.qty)
        cost = Decimal(pos.cost_usdc)
        if qty <= 0:
            c.execute(text("UPDATE positions SET state='CANCELLED', closed_at=:n, updated_at=now() WHERE id=:p"),
                      {"p": pos.id, "n": now})
            repo.event(c, pos.id, "ENTRY_UNFILLED", {"client_order_id": o.client_order_id, "status": o.status})
            return
        # Dust aus frueheren Positionen desselben Coins wird zugeschlagen (wieder verkaufbar)
        dust = repo.kv_get(c, "dust", {}) or {}
        dq = Decimal(dust.pop(o.symbol, "0"))
        if dq > 0:
            c.execute(text("UPDATE positions SET qty=qty+:d WHERE id=:p"), {"d": dq, "p": pos.id})
            repo.kv_set(c, "dust", dust)
            qty += dq
        p = load_params(c, pos.params_version)
        T, S_now = self._market(c, o.symbol)
        S = Decimal(pos.s_entry) if pos.s_entry is not None else S_now
        T = T if T is not None else Decimal(0)
        # Einstand nur aus der gekauften Menge: zugeschlagener Dust hat keinen Einstand (frueher abgeschrieben)
        # und darf E und damit den Stop nicht nach unten ziehen.
        E = cost / (qty - dq)
        stop = stops.initial_stop(E, S, T, p)
        r_unit = E - stop                     # Risiko je Stueck in USDC (CPOS-API: r_unit)
        r_usdc = qty * r_unit                 # Risiko der ganzen Position in USDC (Basis fuer R-Vielfache)
        sbar = Decimal(pos.sigma_bar) if pos.sigma_bar is not None else sigma_per_bar(S, p)
        c.execute(text("UPDATE positions SET state='OPEN', avg_entry_price=:e, initial_stop_price=:s, stop_price=:s, "
                       "stop_kind='INITIAL', high_water_price=:h, r_unit=:r, r_usdc=:ru, s_entry=:S, sigma_bar=:sb, "
                       "opened_at=coalesce(opened_at,:n), last_entry_at=:n, updated_at=now() WHERE id=:p"),
                  {"e": E, "s": stop, "h": o.avg_fill_price or E, "r": r_unit, "ru": r_usdc, "S": S, "sb": sbar,
                   "n": now, "p": pos.id})
        repo.event(c, pos.id, "OPENED", {"qty": fmt(qty), "avg_entry_price": fmt(E), "sigma_bar": fmt(sbar),
                                         "stop_price": fmt(stop), "r_unit": fmt(r_unit), "r_usdc": fmt(r_usdc),
                                         "s_12h": fmt(S), "stop_distance_pct": fmt(r_unit / E * 100)})

    def _finalize_topup(self, c: Connection, o, pos, now: datetime) -> None:
        if Decimal(o.filled_base) <= 0:
            repo.event(c, pos.id, "ENTRY_UNFILLED", {"client_order_id": o.client_order_id, "intent": "TOPUP"})
            return
        p = load_params(c)
        T, S = self._market(c, o.symbol)
        S = S or Decimal(pos.s_entry)
        T = T if T is not None else Decimal(0)
        new_stop = stops.topup_stop(Decimal(pos.stop_price), Decimal(o.avg_fill_price), S, T, p)
        qty = Decimal(pos.qty)
        E = Decimal(pos.cost_usdc) / qty
        kind = "INITIAL"
        if p.topup_require_breakeven:         # Nachkauf war nur erlaubt, weil der Stop auf den Break-even passt
            be = stops.breakeven_price(E, p)
            new_stop = max(new_stop, be)
            if new_stop >= be:
                kind = "BREAKEVEN"
        raised = new_stop > Decimal(pos.stop_price)
        # Risiko je Stueck neu: neuer Einstand minus neuer Stop. Liegt der Stop schon ueber dem Einstand
        # (Break-even/Trailing), bleibt die bisherige Risikoeinheit stehen.
        r_unit = E - new_stop if E > new_stop else Decimal(pos.r_unit)
        c.execute(text("UPDATE positions SET avg_entry_price=:e, stop_price=:s, stop_kind=CASE WHEN :r THEN :k "
                       "ELSE stop_kind END, last_entry_at=:n, params_version=:v, s_entry=:S, sigma_bar=:sb, "
                       "r_unit=:ru, r_usdc=:rq, updated_at=now() WHERE id=:p"),
                  {"e": E, "s": new_stop, "r": raised, "k": kind, "n": now, "v": p.version, "S": S, "sb": sigma_per_bar(S, p),
                   "ru": r_unit, "rq": qty * r_unit, "p": pos.id})
        repo.event(c, pos.id, "TOPPED_UP", {"avg_entry_price": fmt(E), "stop_price": fmt(new_stop),
                                            "stop_raised": raised, "r_unit": fmt(r_unit)})

    def _finalize_exit(self, c: Connection, o, pos, now: datetime) -> None:
        if o.status == "REJECTED":
            c.execute(text("UPDATE positions SET state='ERROR', updated_at=now() WHERE id=:p"), {"p": pos.id})
            repo.alert(c, "CRITICAL", "EXIT_REJECTED", f"Verkauf {o.symbol} von CEXE abgelehnt ({o.reject_reason}) - "
                       "Position ungeschuetzt, bitte pruefen", {"position_id": pos.id, "client_order_id": o.client_order_id})
            return
        qty = Decimal(pos.qty)
        info = self.product(o.symbol)
        q = self.quotes.latest(to_binance(o.symbol))
        bid = q.bid if q else Decimal(o.avg_fill_price or 0)
        sellable = floor_to_step(qty, info.step_size)
        p = load_params(c, pos.params_version)
        dust_limit = max(p.dust_limit_usdc, info.min_notional)
        if sellable > 0 and sellable * bid >= dust_limit:
            # Rest ueber der Mindestgroesse sofort mit neuer ID nachverkaufen
            n = c.execute(text("SELECT count(*) FROM orders WHERE position_id=:p AND side='SELL'"), {"p": pos.id}).scalar()
            oid = self.create(c, key=f"pos{pos.id}:exit:{n + 1}", position_id=pos.id, symbol=o.symbol, side="SELL",
                              order_type="MARKET", intent=o.intent, base=sellable, exit_reason=o.exit_reason)
            log.info("Rest %s %s wird nachverkauft (Order %s)", sellable, o.symbol, oid)
            return
        dust = repo.kv_get(c, "dust", {}) or {}
        if qty > 0:
            dust[o.symbol] = str(Decimal(dust.get(o.symbol, "0")) + qty)
            repo.kv_set(c, "dust", dust)
        c.execute(text("UPDATE positions SET state='CLOSED', exit_reason=:r, closed_at=:n, dust_qty=:d, qty=0, "
                       "cost_usdc=0, updated_at=now() WHERE id=:p"),
                  {"r": o.exit_reason, "n": now, "d": qty, "p": pos.id})
        realized = c.execute(text("SELECT realized_pnl FROM positions WHERE id=:p"), {"p": pos.id}).scalar()
        repo.event(c, pos.id, "CLOSED", {"exit_reason": o.exit_reason, "realized_pnl": fmt(Decimal(realized))})

    # --- Hilfen ---------------------------------------------------------------------------
    def _set(self, order_id: int, **fields) -> None:
        with self.engine.begin() as c:
            self._set_c(c, order_id, **fields)

    @staticmethod
    def _set_c(c: Connection, order_id: int, **fields) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k}=:{k}" if k not in ("exchange_order_id", "reject_reason") else f"{k}=coalesce(:{k}, {k})"
                         for k in fields)
        c.execute(text(f"UPDATE orders SET {sets}, updated_at=now() WHERE id=:_id"), {**fields, "_id": order_id})


__all__ = ["OrderManager", "client_order_id", "RiskParams"]
