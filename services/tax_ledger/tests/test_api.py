import io
import zipfile
from datetime import UTC, datetime
from decimal import Decimal

from fastapi.testclient import TestClient

from cpms_common.db import make_engine
from cpms_common.testing import put_quote, quotes_engine
from tax_ledger.api import create_app

T1 = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)
T2 = datetime(2026, 10, 3, 12, 0, tzinfo=UTC)


def _client(make_db):
    qe = quotes_engine(make_db("quotes"))
    for t, eurusdc in ((T1, Decimal(1) / Decimal("0.94")), (T2, Decimal(1) / Decimal("0.93"))):
        put_quote(qe, "EURUSDC", t, eurusdc)
        put_quote(qe, "BNBUSDC", t, "600")
    return TestClient(create_app(make_engine(make_db("tax")), qe))


def body(trade_id, at, side, qq, fee="0.0001"):
    return {"exchange": "binance", "account_id": "binance-main", "trade_id": trade_id, "order_id": "1",
            "executed_at": at.isoformat(), "symbol": "BTCUSDC", "side": side, "base_asset": "BTC",
            "quote_asset": "USDC", "base_quantity": "0.01", "quote_quantity": qq, "execution_price": "100000",
            "fee_asset": "BNB", "fee_quantity": fee}


def test_ingest_idempotent_valuation_and_mock_rejection(make_db):
    cl = _client(make_db)
    cl.post("/v1/movements", json={"movement_type": "CRYPTO_DEPOSIT", "asset": "USDC", "quantity": "1000",
                                   "occurred_at": "2026-10-01T12:00:00Z", "account_id": "binance-main",
                                   "value_eur": "920"})
    cl.post("/v1/movements", json={"movement_type": "CRYPTO_DEPOSIT", "asset": "BNB", "quantity": "1",
                                   "occurred_at": "2026-10-01T12:00:00Z", "account_id": "binance-main",
                                   "value_eur": "500"})
    r = cl.post("/v1/executions", json=body("111", T1, "BUY", "1000"))
    assert r.status_code == 201 and Decimal(r.json()["gross_value_eur"]) == Decimal("940")
    assert cl.post("/v1/executions", json=body("111", T1, "BUY", "1000")).json()["status"] == "DUPLICATE"
    assert cl.post("/v1/executions", json=body("222", T2, "SELL", "1100")).status_code == 201
    # MOCK-Fills nie (feste Regel)
    r = cl.post("/v1/executions", json=body("MOCK-5", T2, "SELL", "1100"))
    assert r.status_code == 422 and r.json()["error"] == "MOCK_FILL_REJECTED"
    s = cl.get("/v1/reports/2026/summary").json()
    # USDC +20, BTC +83 abzueglich BNB-Gebuehren; BNB-Gebuehren mit eigenem Ergebnis
    assert Decimal(s["by_asset_eur"]["USDC"]) == Decimal("20.00")
    assert Decimal("82") < Decimal(s["by_asset_eur"]["BTC"]) < Decimal("83")
    assert "BNB" in s["by_asset_eur"] and s["trade_executions"] == 2
    z = zipfile.ZipFile(io.BytesIO(cl.get("/v1/reports/2026/export").content))
    names = z.namelist()
    assert "tax-report-DE-2026/reports/taxable-disposals.csv" in names
    assert "tax-report-DE-2026/checksums.sha256" in names
    bal = cl.get("/v1/balances", params={"at": "2026-10-02T13:00:00Z"}).json()["balances"]["binance-main"]
    assert Decimal(bal["BTC"]) == Decimal("0.01")
    r1 = cl.post("/v1/recalculate").json()
    r2 = cl.post("/v1/recalculate").json()
    assert r1["result_hash"] == r2["result_hash"]


def test_missing_eur_rate_is_flagged(make_db):
    cl = _client(make_db)
    r = cl.post("/v1/executions", json=body("333", datetime(2026, 11, 1, tzinfo=UTC), "BUY", "1000"))
    assert r.status_code == 201 and r.json()["gross_value_eur"] is None and r.json()["warnings"]
