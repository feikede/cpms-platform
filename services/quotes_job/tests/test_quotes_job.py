import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
from sqlalchemy import text

from cpms_common.db import make_engine
from cpms_common.migrate import apply_migrations, find_migrations_dir
from quotes_job import backfill, fetch
from quotes_job.binance import BinancePublic

NOW = datetime(2026, 12, 9, 8, 15, 30, tzinfo=UTC)


def _api(handler):
    return BinancePublic(httpx.Client(transport=httpx.MockTransport(handler)), base_url="http://binance")


def _engine(make_db):
    eng = make_engine(make_db("quotes"))
    apply_migrations(eng, find_migrations_dir(fetch.__file__))
    return eng


def test_fetch_once_stores_plausible_rows(make_db):
    eng = _engine(make_db)

    def handler(req: httpx.Request):
        syms = json.loads(req.url.params["symbols"])
        assert "EURUSDC" in syms
        return httpx.Response(200, json=[
            {"symbol": "BTCUSDC", "bidPrice": "90000.01", "askPrice": "90000.02"},
            {"symbol": "EURUSDC", "bidPrice": "1.0811", "askPrice": "1.0813"},
            {"symbol": "ETHUSDC", "bidPrice": "3000", "askPrice": "2999"},  # unplausibel
        ])

    n = fetch.fetch_once(eng, _api(handler), ["BTCUSDC", "ETHUSDC", "EURUSDC"], now=lambda: NOW)
    assert n == 2
    with eng.connect() as c:
        rows = c.execute(text("SELECT symbol, minute, bid, source FROM price_quote ORDER BY symbol")).all()
    assert [r.symbol for r in rows] == ["BTCUSDC", "EURUSDC"]
    assert rows[0].bid == Decimal("90000.01")
    assert rows[0].minute == NOW.replace(second=0)
    # zweiter Lauf in derselben Minute schreibt nichts doppelt
    assert fetch.fetch_once(eng, _api(handler), ["BTCUSDC", "EURUSDC"], now=lambda: NOW) == 0


def test_fetch_gives_up_after_retries(make_db):
    eng = _engine(make_db)
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(503)

    n = fetch.fetch_once(eng, _api(handler), ["BTCUSDC"], now=lambda: NOW, sleep=lambda s: None)
    assert n == 0 and len(calls) == 3
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM price_quote")).scalar() == 0
        assert c.execute(text("SELECT ok FROM fetch_log")).scalar() is False


def test_fill_gaps_with_klines(make_db):
    eng = _engine(make_db)
    end = NOW.replace(second=0) - timedelta(minutes=2)
    # alle Minuten der letzten Stunde vorhanden ausser drei
    with eng.begin() as c:
        for i in range(61):
            m = end - timedelta(minutes=i)
            if i in (10, 11, 30):
                continue
            c.execute(text("INSERT INTO price_quote VALUES ('BTCUSDC', :m, 1, 1, 'ticker', now())"), {"m": m})

    def handler(req):
        start = int(req.url.params["startTime"])
        stop = int(req.url.params["endTime"])
        rows = []
        t = start
        while t <= stop:
            rows.append([t, "1", "1", "1", "2.5", "0", t + 59999])
            t += 60000
        return httpx.Response(200, json=rows)

    n = backfill.fill_gaps(eng, _api(handler), ["BTCUSDC"], hours=1, now=NOW)
    assert n == 3
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM price_quote WHERE source='kline'")).scalar() == 3


def test_ranges():
    t = datetime(2026, 1, 1, tzinfo=UTC)
    mins = [t, t + timedelta(minutes=1), t + timedelta(minutes=5)]
    r = backfill._ranges(mins)
    assert r == [(t, t + timedelta(minutes=2)), (t + timedelta(minutes=5), t + timedelta(minutes=6))]
