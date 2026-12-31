"""LIVE-Backend gegen simulierte Binance-Antworten (kein Netz)."""
import json
from decimal import Decimal

import httpx
import pytest

from cexe.binance import BinanceBackend, map_error
from cexe.config import Settings
from cexe.models import BackendRejected, BackendUncertain, OrderRequest, ProductRules

RULES = ProductRules("ETH-USDC", Decimal("0.0001"), Decimal("5"))


def _backend(handler):
    s = Settings(mode="LIVE", binance_api_key="k", binance_api_secret="s")
    return BinanceBackend(s, httpx.Client(base_url="http://b", transport=httpx.MockTransport(handler)))


def test_market_buy_maps_fills_with_exchange_time():
    seen = {}

    def handler(req: httpx.Request):
        if req.url.path == "/api/v3/order":
            seen.update(dict(req.url.params))
            assert req.headers["X-MBX-APIKEY"] == "k"
            return httpx.Response(200, json={"orderId": 77, "status": "FILLED", "executedQty": "0.1",
                                             "transactTime": 1765268100000, "fills": []})
        if req.url.path == "/api/v3/myTrades":
            return httpx.Response(200, json=[{"id": 5, "price": "3000.1", "qty": "0.1", "quoteQty": "300.01",
                                              "commission": "0.0004", "commissionAsset": "BNB",
                                              "time": 1765268100123}])
        raise AssertionError(req.url)

    res = _backend(handler).execute(None, OrderRequest(client_order_id="c1", product_id="ETH-USDC", side="BUY",
                                                       type="MARKET", quote_size="300"), RULES)
    assert seen["quoteOrderQty"] == "300" and seen["symbol"] == "ETHUSDC" and "signature" in seen
    assert res.status == "FILLED" and res.exchange_order_id == "77"
    f = res.fills[0]
    assert f.fee_asset == "BNB" and f.exchange_trade_id == "5" and f.ts_source == "EXCHANGE"
    assert f.ts.year == 2025 or f.ts.year == 2026
    assert len(res.raw) == 2


def test_errors():
    def handler(req):
        return httpx.Response(400, json={"code": -2010, "msg": "Account has insufficient balance for requested action."})

    with pytest.raises(BackendRejected) as e:
        _backend(handler).execute(None, OrderRequest(client_order_id="c", product_id="ETH-USDC", side="SELL",
                                                     type="MARKET", base_size="1"), RULES)
    assert e.value.reason == "INSUFFICIENT_FUNDS"
    assert map_error(-1013, "Filter failure: NOTIONAL") == "MIN_SIZE"
    assert map_error(-1121, "Invalid symbol.") == "UNKNOWN_PRODUCT"

    def h500(req):
        return httpx.Response(502)

    with pytest.raises(BackendUncertain):
        _backend(h500).execute(None, OrderRequest(client_order_id="c", product_id="ETH-USDC", side="SELL",
                                                  type="MARKET", base_size="1"), RULES)


def test_limit_ioc_quantity_and_balances():
    seen = {}

    def handler(req):
        if req.url.path == "/api/v3/order":
            seen.update(dict(req.url.params))
            return httpx.Response(200, json={"orderId": 1, "status": "EXPIRED", "executedQty": "0"})
        if req.url.path == "/api/v3/account":
            return httpx.Response(200, json={"balances": [{"asset": "USDC", "free": "10", "locked": "2"}]})
        raise AssertionError(req.url)

    b = _backend(handler)
    res = b.execute(None, OrderRequest(client_order_id="c", product_id="ETH-USDC", side="BUY", type="LIMIT_IOC",
                                       quote_size="250", limit_price="3105.88"), RULES)
    assert seen["timeInForce"] == "IOC" and seen["quantity"] == "0.0804" and res.status == "EXPIRED"
    bal, holds = b.balances()
    assert bal["USDC"] == Decimal("12") and holds["USDC"] == Decimal("2")
    assert json.loads(json.dumps({"ok": True}))


def test_limit_price_is_rounded_to_tick_size():
    """CPMS sendet ask * 1,003 mit 8 Nachkommastellen; Binance akzeptiert nur Vielfache von tickSize."""
    sent = []

    def handler(req):
        if req.url.path == "/api/v3/exchangeInfo":
            return httpx.Response(200, json={"symbols": [{"symbol": "BTCUSDC", "status": "TRADING", "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.01000000"},
                {"filterType": "LOT_SIZE", "stepSize": "0.00001000"},
                {"filterType": "NOTIONAL", "minNotional": "5.00000000"}]}]})
        sent.append(dict(req.url.params))
        return httpx.Response(200, json={"orderId": 1, "status": "EXPIRED", "executedQty": "0"})

    b = _backend(handler)
    rules = ProductRules("BTC-USDC", Decimal("0.00001"), Decimal("5"))
    b.load_filters({"BTC-USDC": rules})
    assert rules.tick_size == Decimal("0.01")
    for side, size in (("BUY", {"quote_size": "500"}), ("SELL", {"base_size": "0.005"})):
        b.execute(None, OrderRequest(client_order_id=side, product_id="BTC-USDC", side=side, type="LIMIT_IOC",
                                     limit_price="97291.01003", **size), rules)
    assert [s["price"] for s in sent] == ["97291.01", "97291.02"]


def test_ready_reloads_missing_filters():
    state = {"ok": False}

    def handler(req):
        if req.url.path == "/api/v3/exchangeInfo":
            if not state["ok"]:
                return httpx.Response(503)
            return httpx.Response(200, json={"symbols": [{"symbol": "ETHUSDC", "status": "TRADING", "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.01000000"}]}]})
        return httpx.Response(200, json={})

    b = _backend(handler)
    b.s.products = {"ETH-USDC": ProductRules("ETH-USDC", Decimal("0.0001"), Decimal("5"))}
    assert b.ready() == (False, ["Boersenfilter fehlen: ETH-USDC"])
    state["ok"] = True
    assert b.ready() == (True, [])
