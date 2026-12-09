from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from cexe.api import create_app
from cexe.config import Settings
from cexe.models import ProductRules
from cpms_common.db import make_engine
from cpms_common.testing import put_quote, quotes_engine

NOW = datetime(2026, 12, 9, 8, 15, 20, tzinfo=UTC)


def _setup(make_db, **kw):
    qe = quotes_engine(make_db("quotes"))
    m = NOW.replace(second=0)
    put_quote(qe, "ETHUSDC", m, "3000.00", "3000.50", fetched_at=NOW - timedelta(seconds=10))
    put_quote(qe, "BTCUSDC", m, "90000", "90001", fetched_at=NOW - timedelta(seconds=10))
    put_quote(qe, "BNBUSDC", m, "600", "600.1", fetched_at=NOW - timedelta(seconds=10))
    s = Settings(mode="MOCK", db_url="", products={
        "ETH-USDC": ProductRules("ETH-USDC", Decimal("0.0001"), Decimal("5")),
        "BTC-USDC": ProductRules("BTC-USDC", Decimal("0.00001"), Decimal("5"))},
        mock_start_balances={"USDC": Decimal("5000"), "BNB": Decimal("1")}, mock_seed=42, **kw)
    eng = make_engine(make_db("cexe"))
    app = create_app(s, engine=eng, quotes_engine=qe, clock=lambda: NOW)
    return TestClient(app), qe


def test_market_buy_sell_roundtrip(make_db):
    cl, _ = _setup(make_db)
    r = cl.post("/orders", json={"client_order_id": "o1", "product_id": "ETH-USDC", "side": "BUY",
                                  "type": "MARKET", "quote_size": "300"})
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["status"] == "FILLED" and len(o["fills"]) == 1
    f = o["fills"][0]
    price = Decimal(f["price"])
    assert Decimal("3000.50") * Decimal("1.0001") <= price <= Decimal("3000.50") * Decimal("1.0005")
    assert f["fee_asset"] == "BNB" and f["exchange_trade_id"].startswith("MOCK-") and f["ts_source"] == "EXCHANGE"
    assert Decimal(f["base"]) == Decimal("0.0999")
    assert o["fees_by_asset"] == {"BNB": f["fee"]}
    # Idempotenz: gleiches POST liefert denselben Zustand, keine zweite Order
    r2 = cl.post("/orders", json={"client_order_id": "o1", "product_id": "ETH-USDC", "side": "BUY",
                                   "type": "MARKET", "quote_size": "300.00"})
    assert r2.status_code == 200 and r2.json()["fills"][0]["fill_id"] == f["fill_id"]
    # gleiche ID, anderer Inhalt
    r3 = cl.post("/orders", json={"client_order_id": "o1", "product_id": "ETH-USDC", "side": "BUY",
                                   "type": "MARKET", "quote_size": "200"})
    assert r3.status_code == 400 and r3.json()["reject_reason"] == "DUPLICATE_CLIENT_ORDER_ID"
    bal = cl.get("/balances").json()
    assert Decimal(bal["balances"]["ETH"]) == Decimal("0.0999")
    assert Decimal(bal["balances"]["USDC"]) == Decimal(5000) - Decimal(f["quote"])
    # Verkauf
    r = cl.post("/orders", json={"client_order_id": "o2", "product_id": "ETH-USDC", "side": "SELL",
                                  "type": "MARKET", "base_size": "0.0999"})
    assert r.status_code == 200 and r.json()["status"] == "FILLED"
    assert Decimal(r.json()["fills"][0]["price"]) < Decimal("3000")
    raw = cl.get("/orders/o2/raw").json()
    assert raw["mode"] == "MOCK" and '"mock": true' in raw["responses"][0]["payload"]
    assert len(raw["responses"][0]["sha256"]) == 64


def test_rejections(make_db):
    cl, _ = _setup(make_db)
    r = cl.post("/orders", json={"client_order_id": "x1", "product_id": "ETH-USDC", "side": "BUY",
                                  "type": "MARKET", "quote_size": "1"})
    assert r.status_code == 400 and r.json()["reject_reason"] == "MIN_SIZE"
    assert cl.get("/orders/x1").json()["status"] == "REJECTED"
    r = cl.post("/orders", json={"client_order_id": "x2", "product_id": "ETH-USDC", "side": "BUY",
                                  "type": "MARKET", "quote_size": "6000"})
    assert r.json()["reject_reason"] == "INSUFFICIENT_FUNDS"
    r = cl.post("/orders", json={"client_order_id": "x3", "product_id": "DOGE-USDC", "side": "BUY",
                                  "type": "MARKET", "quote_size": "10"})
    assert r.json()["reject_reason"] == "UNKNOWN_PRODUCT"
    r = cl.post("/orders", json={"client_order_id": "x4", "product_id": "ETH-USDC", "side": "SELL",
                                  "type": "MARKET", "base_size": "1"})
    assert r.json()["reject_reason"] == "INSUFFICIENT_FUNDS"
    assert cl.get("/orders/unknown").status_code == 404


def test_limit_ioc_expires_when_limit_violated(make_db):
    cl, _ = _setup(make_db)
    r = cl.post("/orders", json={"client_order_id": "l1", "product_id": "ETH-USDC", "side": "BUY",
                                  "type": "LIMIT_IOC", "quote_size": "300", "limit_price": "3000.00"})
    assert r.json()["status"] == "EXPIRED" and r.json()["fills"] == []
    r = cl.post("/orders", json={"client_order_id": "l2", "product_id": "ETH-USDC", "side": "BUY",
                                  "type": "LIMIT_IOC", "quote_size": "300", "limit_price": "3010"})
    assert r.json()["status"] == "FILLED"
    assert Decimal(r.json()["fills"][0]["base"]) == Decimal("0.0996")   # 300/3010 abgerundet


def test_stale_quote_gives_503_and_ready_false(make_db):
    cl, qe = _setup(make_db, mock_max_price_age_sec=5)
    r = cl.post("/orders", json={"client_order_id": "s1", "product_id": "ETH-USDC", "side": "BUY",
                                  "type": "MARKET", "quote_size": "100"})
    assert r.status_code == 503
    assert cl.get("/orders/s1").status_code == 404     # nie entstanden -> Retry mit derselben ID sicher
    assert cl.get("/ready").status_code == 503
    assert cl.get("/config").json()["mode"] == "MOCK"


def test_lost_response_then_retry_returns_same_order(make_db):
    cl, _ = _setup(make_db, mock_fault_lost_response=1.0)
    body = {"client_order_id": "lr", "product_id": "BTC-USDC", "side": "BUY", "type": "MARKET", "quote_size": "100"}
    assert cl.post("/orders", json=body).status_code == 503
    o = cl.get("/orders/lr").json()
    assert o["status"] == "FILLED"
    assert cl.post("/orders", json=body).json()["fills"][0]["fill_id"] == o["fills"][0]["fill_id"]
