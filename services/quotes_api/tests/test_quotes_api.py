from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import text

from cpms_common.db import make_engine
from cpms_common.migrate import apply_migrations
from pathlib import Path
from quotes_api.app import create_app

MIG = Path(__file__).resolve().parents[2] / "quotes_job" / "migrations"


def test_prices_compatible_format(make_db):
    eng = make_engine(make_db("quotes"))
    apply_migrations(eng, MIG)
    t0 = datetime(2026, 12, 9, 8, 0, tzinfo=UTC)
    with eng.begin() as c:
        for i in range(120):
            for s, p in (("BTCUSDC", 90000), ("EURUSDC", 1.08)):
                c.execute(text("INSERT INTO price_quote VALUES (:s, :m, :b, :a, 'ticker', now())"),
                          {"s": s, "m": t0 + timedelta(minutes=i), "b": p, "a": p * 1.0001})
    cl = TestClient(create_app(eng))
    r = cl.get("/prices", params={"start_time": "2026-12-09T08:00:00Z", "end_time": "2026-12-09T08:02:00Z"})
    assert r.status_code == 200
    body = r.json()
    assert body["metadata"]["total_records"] == 3
    q = body["data"][0]["quotes"]
    assert set(q) == {"BTC", "EUR"} and q["BTC"]["volume_24h"] == 0 and q["BTC"]["source"] == "ticker"
    r = cl.get("/prices", params={"start_time": "2026-12-09", "end_time": "2026-12-10", "interval": "1h",
                                  "currencies": "btc"})
    assert [list(d["quotes"]) for d in r.json()["data"]] == [["BTC"], ["BTC"]]
    assert cl.get("/prices", params={"start_time": "2026-01-01", "end_time": "2026-03-01"}).status_code == 400
    assert cl.get("/prices").status_code == 400
    assert cl.get("/currencies").json() == {"currencies": ["BTC", "EUR"], "count": 2}
    assert cl.get("/stats").json()["total_records"] == 240
