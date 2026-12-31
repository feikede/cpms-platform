"""CPMS + CEXE im LIVE-Modus gegen eine simulierte Boerse: Stop-Verkauf geht beim Senden verloren.

Geprueft wird vor allem, dass bei unklarem Ausgang nie doppelt verkauft wird.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from cexe.api import create_app as cexe_app
from cexe.binance import BinanceBackend
from cexe.config import Settings as CexeSettings
from cexe.models import ProductRules
from cpms.execution.cexe_client import CexeClient
from cpms.execution.orders import OrderManager
from cpms.settings import Settings as CpmsSettings
from cpms_common.db import make_engine
from cpms_common.migrate import apply_migrations
from cpms_common.quotes import QuoteReader
from cpms_common.testing import REPO, put_quote, quotes_engine
from cpms_common.timeutil import utcnow

pytestmark = pytest.mark.e2e


class FakeBinance:
    """Merkt sich ausgefuehrte Orders; `lose`: Anfrage kommt nie an, `lose_reply`: ausgefuehrt, Antwort fehlt."""

    def __init__(self):
        self.orders: dict[str, dict] = {}
        self.posts: list[str] = []
        self.lose = self.lose_reply = self.hide_order = self.all_orders_down = self.trades_down = False

    def __call__(self, req: httpx.Request) -> httpx.Response:
        p, path = dict(req.url.params), req.url.path
        if path == "/api/v3/order" and req.method == "POST":
            self.posts.append(p["newClientOrderId"])
            if self.lose:
                raise httpx.ReadTimeout("weg")
            n = len(self.orders) + 1
            self.orders[p["newClientOrderId"]] = {"orderId": n, "clientOrderId": p["newClientOrderId"],
                                                  "status": "FILLED", "executedQty": p["quantity"]}
            if self.lose_reply:
                raise httpx.ReadTimeout("Antwort weg")
            return httpx.Response(200, json=self.orders[p["newClientOrderId"]])
        if path == "/api/v3/order":
            o = self.orders.get(p["origClientOrderId"])
            if o is None or self.hide_order:
                code = -2013 if req.method == "GET" else -2011
                return httpx.Response(400, json={"code": code, "msg": "Order does not exist."})
            return httpx.Response(200, json=o)
        if path == "/api/v3/allOrders":
            return httpx.Response(503) if self.all_orders_down else httpx.Response(200, json=list(self.orders.values()))
        if path == "/api/v3/myTrades":
            if self.trades_down:
                return httpx.Response(503)
            o = next(o for o in self.orders.values() if str(o["orderId"]) == p["orderId"])
            q = Decimal(o["executedQty"])
            return httpx.Response(200, json=[{"id": o["orderId"], "price": "3000", "qty": str(q), "quoteQty": str(q * 3000),
                                              "commission": "0", "commissionAsset": "BNB", "time": 1798700000000}])
        raise AssertionError(req.url)


@pytest.fixture
def live(make_db):
    fake = FakeBinance()
    qe = quotes_engine(make_db("quotes"))
    now = utcnow()
    put_quote(qe, "ETHUSDC", now.replace(second=0, microsecond=0), 3000, 3001)
    s = CexeSettings(mode="LIVE", binance_api_key="k", binance_api_secret="s",
                     products={"ETH-USDC": ProductRules("ETH-USDC", Decimal("0.0001"), Decimal("5"))})
    cexe_db = make_engine(make_db("cexe"))
    backend = BinanceBackend(s, httpx.Client(base_url="http://b", transport=httpx.MockTransport(fake)))
    cexe = TestClient(cexe_app(s, engine=cexe_db, backend=backend))
    db = make_engine(make_db("cpms"))
    apply_migrations(db, REPO / "services" / "cpms" / "migrations")
    clock = {"t": now}
    om = OrderManager(db, CexeClient(client=cexe), QuoteReader(qe), CpmsSettings(), lambda: clock["t"])
    om.load_cexe_config()
    with db.begin() as c:
        pid = c.execute(text("INSERT INTO positions(symbol, state, qty, cost_usdc, avg_entry_price, exit_reason) "
                             "VALUES ('ETH','EXIT_PENDING',0.1,310,3100,'STOP_LOSS') RETURNING id")).scalar()
        oid = om.create(c, key="t:exit:1", position_id=pid, symbol="ETH", side="SELL", order_type="MARKET",
                        intent="EXIT_STOP", base=Decimal("0.1"), exit_reason="STOP_LOSS")

    def run(seconds: int):
        for _ in range(seconds // 5):
            clock["t"] += timedelta(seconds=5)
            om.poll_open()

    def age():      # CEXE-Order ist aelter als LOST_AFTER_SEC
        with cexe_db.begin() as c:
            c.execute(text("UPDATE orders SET created_at = created_at - interval '2 minutes'"))

    def state():
        with db.connect() as c:
            return c.execute(text("SELECT state FROM positions WHERE id=:p"), {"p": pid}).scalar()

    om.send_first = lambda: om.send(oid)
    return fake, om, run, age, state


def test_lost_sell_is_repeated_once_with_new_id(live):
    fake, om, run, age, state = live
    fake.lose = True
    om.send_first()
    run(120)
    assert len(fake.posts) == 1 and state() == "EXIT_PENDING"      # Frist laeuft noch: nichts wiederholen
    fake.lose = False
    age()
    run(30)
    assert state() == "CLOSED"
    assert len(fake.posts) == 2 and len(set(fake.posts)) == 2 and len(fake.orders) == 1


def test_executed_sell_with_lost_reply_is_not_repeated(live):
    fake, om, run, age, state = live
    fake.lose_reply = True
    om.send_first()
    age()
    run(30)
    assert state() == "CLOSED" and len(fake.posts) == 1


def test_order_missing_in_first_source_is_found_in_all_orders(live):
    fake, om, run, age, state = live
    fake.lose_reply = fake.hide_order = True
    om.send_first()
    age()
    run(30)
    assert state() == "CLOSED" and len(fake.posts) == 1


def test_no_repeat_while_second_source_is_down(live):
    fake, om, run, age, state = live
    fake.lose_reply = fake.hide_order = fake.all_orders_down = True
    om.send_first()
    age()
    run(120)
    assert state() == "EXIT_PENDING" and len(fake.posts) == 1
    fake.all_orders_down = False
    run(30)
    assert state() == "CLOSED" and len(fake.posts) == 1


def test_filled_order_without_trades_is_not_sold_again(live):
    fake, om, run, age, state = live
    fake.trades_down = True
    om.send_first()
    run(60)
    assert state() == "EXIT_PENDING" and len(fake.posts) == 1
    fake.trades_down = False
    run(30)
    assert state() == "CLOSED" and len(fake.posts) == 1
