"""LIVE-Modus: Spot-Handel an Binance (REST, signiert mit HMAC-SHA256).

Status: implementiert und mit simulierten Antworten getestet, NOCH NICHT gegen die echte Boerse geprueft.
Vor dem ersten LIVE-Einsatz: Testnet (BINANCE_BASE_URL=https://testnet.binance.vision) durchspielen.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from decimal import Decimal
from urllib.parse import urlencode

import httpx

from cpms_common.decimals import floor_to_step, fmt
from cpms_common.symbols import product_to_binance
from cpms_common.timeutil import from_ms, utcnow

from .config import Settings
from .models import (BackendRejected, BackendUncertain, BackendUnavailable, ExecResult, Fill, OrderRequest,
                     ProductRules)

log = logging.getLogger(__name__)

STATUS_MAP = {
    "NEW": "SUBMITTED", "PENDING_NEW": "SUBMITTED", "PARTIALLY_FILLED": "PARTIALLY_FILLED", "FILLED": "FILLED",
    "CANCELED": "CANCELLED", "PENDING_CANCEL": "SUBMITTED", "REJECTED": "REJECTED", "EXPIRED": "EXPIRED",
    "EXPIRED_IN_MATCH": "EXPIRED",
}


# So lange nach dem Anlegen gilt eine an der Boerse unbekannte Order als "noch unterwegs". Danach kann sie nicht
# mehr entstehen: Binance verwirft Anfragen, die aelter als recvWindow (5 s) sind.
LOST_AFTER_SEC = 60


def map_error(code: int | None, msg: str) -> str:
    m = (msg or "").lower()
    if code == -2010 and "insufficient balance" in m:
        return "INSUFFICIENT_FUNDS"
    if code == -1013 or "notional" in m or "lot_size" in m:
        return "MIN_SIZE"
    if code == -1121:
        return "UNKNOWN_PRODUCT"
    if code in (-1100, -1101, -1102, -1103, -1104, -1105, -1106, -1111, -1115, -1116, -1117):
        return "VALIDATION_ERROR"
    if code == -2010 and ("disabled" in m or "not permitted" in m):
        return "TRADING_DISABLED"
    return "VALIDATION_ERROR"


class BinanceBackend:
    mode = "LIVE"

    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.s = settings
        self.client = client or httpx.Client(base_url=settings.binance_base_url, timeout=httpx.Timeout(10, connect=5))

    # --- Transport ---------------------------------------------------------------
    def _signed(self, method: str, path: str, params: dict) -> httpx.Response:
        if not (self.s.binance_api_key and self.s.binance_api_secret):
            raise BackendUnavailable("BINANCE_API_KEY/SECRET fehlen")
        p = {k: v for k, v in params.items() if v is not None}
        p["timestamp"] = int(time.time() * 1000)
        p["recvWindow"] = self.s.binance_recv_window
        qs = urlencode(p)
        sig = hmac.new(self.s.binance_api_secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
        headers = {"X-MBX-APIKEY": self.s.binance_api_key}
        return self.client.request(method, f"{path}?{qs}&signature={sig}", headers=headers)

    @staticmethod
    def _err(r: httpx.Response) -> tuple[int | None, str]:
        try:
            j = r.json()
            return j.get("code"), j.get("msg", "")
        except ValueError:
            return None, r.text[:300]

    # --- Filter ------------------------------------------------------------------
    def load_filters(self, products: dict[str, ProductRules]) -> None:
        syms = [product_to_binance(p) for p in products]
        try:
            r = self.client.get("/api/v3/exchangeInfo", params={"symbols": json.dumps(syms, separators=(",", ":"))})
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001
            log.warning("exchangeInfo nicht ladbar, nutze Startwerte: %s", e)
            return
        for s in r.json().get("symbols", []):
            pid = next((p for p in products if product_to_binance(p) == s["symbol"]), None)
            if not pid:
                continue
            rules = products[pid]
            rules.trading_enabled = s.get("status") == "TRADING"
            for f in s.get("filters", []):
                if f["filterType"] == "LOT_SIZE":
                    rules.step_size = Decimal(f["stepSize"]).normalize()
                elif f["filterType"] == "PRICE_FILTER":
                    rules.tick_size = Decimal(f["tickSize"]).normalize()
                elif f["filterType"] in ("NOTIONAL", "MIN_NOTIONAL"):
                    rules.min_notional = Decimal(f.get("minNotional", rules.min_notional))
            log.info("Filter %s: step=%s tick=%s min_notional=%s", pid, rules.step_size, rules.tick_size,
                     rules.min_notional)

    # --- Orders ------------------------------------------------------------------
    def execute(self, conn, req: OrderRequest, rules: ProductRules) -> ExecResult:
        if not rules.trading_enabled:
            raise BackendRejected("TRADING_DISABLED", req.product_id)
        symbol = product_to_binance(req.product_id)
        p: dict = {"symbol": symbol, "side": req.side, "newClientOrderId": req.client_order_id,
                   "newOrderRespType": "FULL"}
        if req.type == "MARKET":
            p["type"] = "MARKET"
            if req.side == "BUY":
                p["quoteOrderQty"] = fmt(Decimal(req.quote_size))
            else:
                p["quantity"] = fmt(floor_to_step(Decimal(req.base_size), rules.step_size))
        else:
            # Binance lehnt Preise neben dem Raster ab (-1013 PRICE_FILTER). Kauf ab-, Verkauf aufrunden: das
            # Limit wird nie schlechter als angefordert.
            price = Decimal(req.limit_price)
            if rules.tick_size:
                floored = floor_to_step(price, rules.tick_size)
                price = floored if req.side == "BUY" or floored == price else floored + rules.tick_size
            p.update(type="LIMIT", timeInForce="IOC", price=fmt(price))
            qty = (Decimal(req.quote_size) / Decimal(req.limit_price)) if req.side == "BUY" else Decimal(req.base_size)
            p["quantity"] = fmt(floor_to_step(qty, rules.step_size))
        try:
            r = self._signed("POST", "/api/v3/order", p)
        except httpx.ConnectError as e:
            raise BackendUnavailable(f"Binance nicht erreichbar: {e}") from e
        except httpx.TimeoutException as e:
            raise BackendUncertain(f"Timeout nach dem Senden: {e}") from e
        raw = [("POST /api/v3/order", r.text)]
        if r.status_code in (429, 418):
            raise BackendUnavailable("Binance Rate-Limit")
        if r.status_code >= 500:
            raise BackendUncertain(f"Binance {r.status_code}: Ausgang unbekannt")
        if r.status_code >= 400:
            code, msg = self._err(r)
            raise BackendRejected(map_error(code, msg), f"{code} {msg}")
        body = r.json()
        res = self._from_order(body, symbol, raw)
        if not self._complete(body, res.fills) and body.get("fills"):
            res.fills = self._fills_from_full(body, symbol)
            res.status = STATUS_MAP.get(body.get("status", ""), "SUBMITTED")
        return res

    def refresh(self, order_row) -> ExecResult | None:
        symbol = product_to_binance(order_row["product_id"])
        try:
            r = self._signed("GET", "/api/v3/order", {"symbol": symbol, "origClientOrderId": order_row["client_order_id"]})
        except httpx.HTTPError as e:
            raise BackendUnavailable(str(e)) from e
        if r.status_code == 400:
            code, _ = self._err(r)
            if code == -2013:   # an der Boerse (noch) nicht auffindbar -> bleibt SUBMITTED, nie 404
                return self._resolve_missing(order_row, symbol, r.text)
        if r.status_code >= 400:
            raise BackendUnavailable(f"Binance {r.status_code}")
        return self._from_order(r.json(), symbol, [("GET /api/v3/order", r.text)])

    def _resolve_missing(self, order_row, symbol: str, raw_text: str) -> ExecResult | None:
        """Order an der Boerse unbekannt. Erst wenn sie sicher nicht mehr entstehen kann UND auch in der Orderliste
        (allOrders, zweite Datenquelle) fehlt, gilt sie als verloren: EXPIRED ohne Fill. CPMS verkauft dann mit
        neuer ID nach. Im Zweifel bleibt sie SUBMITTED, damit nie doppelt gehandelt wird."""
        created = order_row["created_at"]
        if (utcnow() - created).total_seconds() < LOST_AFTER_SEC:
            return None
        t0 = int(created.timestamp() * 1000)
        try:
            r = self._signed("GET", "/api/v3/allOrders", {"symbol": symbol, "startTime": t0 - 60_000,
                                                          "endTime": t0 + 600_000, "limit": 1000})
        except httpx.HTTPError as e:
            raise BackendUnavailable(str(e)) from e
        if r.status_code != 200:
            raise BackendUnavailable(f"Binance allOrders {r.status_code}")
        orders = r.json()
        for o in orders:
            if o.get("clientOrderId") == order_row["client_order_id"]:
                return self._from_order(o, symbol, [("GET /api/v3/allOrders", json.dumps(o))])
        if len(orders) >= 1000:      # Liste evtl. abgeschnitten -> kein Beweis
            return None
        log.warning("Order %s hat Binance nie erreicht, gilt als EXPIRED", order_row["client_order_id"])
        return ExecResult(status="EXPIRED", raw=[("GET /api/v3/order", raw_text), ("GET /api/v3/allOrders", r.text)])

    def cancel(self, order_row) -> ExecResult | None:
        symbol = product_to_binance(order_row["product_id"])
        try:
            r = self._signed("DELETE", "/api/v3/order", {"symbol": symbol,
                                                         "origClientOrderId": order_row["client_order_id"]})
        except httpx.HTTPError as e:
            raise BackendUnavailable(str(e)) from e
        if r.status_code >= 500:
            raise BackendUnavailable(f"Binance {r.status_code}")
        return self.refresh(order_row)

    def _from_order(self, body: dict, symbol: str, raw: list) -> ExecResult:
        status = STATUS_MAP.get(body.get("status", ""), "SUBMITTED")
        res = ExecResult(status=status, exchange_order_id=str(body.get("orderId")) if body.get("orderId") else None,
                         raw=raw)
        if Decimal(body.get("executedQty", "0") or "0") > 0 and res.exchange_order_id:
            res.fills = self._my_trades(symbol, res.exchange_order_id, res.raw)
        if not self._complete(body, res.fills):
            res.status = "SUBMITTED"    # Endstatus erst melden, wenn alle Fills da sind (sonst Nachverkauf doppelt)
        return res

    @staticmethod
    def _complete(body: dict, fills: list[Fill]) -> bool:
        return sum((f.base for f in fills), Decimal(0)) == Decimal(body.get("executedQty", "0") or "0")

    def _my_trades(self, symbol: str, order_id: str, raw: list) -> list[Fill]:
        """Fills mit Boersenzeitpunkt (myTrades liefert time je Trade)."""
        try:
            r = self._signed("GET", "/api/v3/myTrades", {"symbol": symbol, "orderId": order_id})
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001
            log.warning("myTrades fehlgeschlagen (%s), Fills folgen beim naechsten GET", e)
            return []
        raw.append(("GET /api/v3/myTrades", r.text))
        return [Fill(fill_id=f"{symbol}-{t['id']}", exchange_trade_id=str(t["id"]), ts=from_ms(int(t["time"])),
                     ts_source="EXCHANGE", base=Decimal(t["qty"]), price=Decimal(t["price"]),
                     quote=Decimal(t["quoteQty"]), fee=Decimal(t["commission"]), fee_asset=t["commissionAsset"])
                for t in r.json()]

    @staticmethod
    def _fills_from_full(body: dict, symbol: str) -> list[Fill]:
        out = []
        for f in body.get("fills", []):
            q = Decimal(f["qty"])
            p = Decimal(f["price"])
            out.append(Fill(fill_id=f"{symbol}-{f['tradeId']}", exchange_trade_id=str(f["tradeId"]),
                            ts=from_ms(int(body["transactTime"])) if body.get("transactTime") else utcnow(),
                            ts_source="EXCHANGE" if body.get("transactTime") else "CEXE_RECEIVED",
                            base=q, price=p, quote=q * p, fee=Decimal(f["commission"]),
                            fee_asset=f["commissionAsset"]))
        return out

    # --- Konto -------------------------------------------------------------------
    def balances(self, conn=None) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
        try:
            r = self._signed("GET", "/api/v3/account", {"omitZeroBalances": "true"})
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise BackendUnavailable(str(e)) from e
        bal, holds = {}, {}
        for b in r.json().get("balances", []):
            free, locked = Decimal(b["free"]), Decimal(b["locked"])
            bal[b["asset"]] = free + locked
            holds[b["asset"]] = locked
        return bal, holds

    def ready(self) -> tuple[bool, list[str]]:
        try:
            r = self.client.get("/api/v3/ping")
            if r.status_code != 200:
                return False, [f"Binance ping {r.status_code}"]
        except httpx.HTTPError as e:
            return False, [f"Binance nicht erreichbar: {e}"]
        if not (self.s.binance_api_key and self.s.binance_api_secret):
            return False, ["BINANCE_API_KEY/SECRET fehlen"]
        if any(r.tick_size is None for r in self.s.products.values()):
            self.load_filters(self.s.products)     # exchangeInfo war beim Start nicht ladbar -> nachholen
            missing = [k for k, r in self.s.products.items() if r.tick_size is None]
            if missing:
                return False, [f"Boersenfilter fehlen: {', '.join(missing)}"]
        return True, []
