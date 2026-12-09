"""quotes-api: Schnittstelle wie die alte Crypto Prices API (specs/quotes_openapi.yml), Daten von Binance.

Abbildung: fetch_id/timestamp = Minute der Kurszeile; Schluessel = Base-Waehrung (BTC, ETH, SOL, BNB, EUR);
price = Mittelkurs; volume_24h immer 0. Erweiterungen (optional): interval=1m|1h|1d, Feld source je Kurs.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Engine

from cpms_common.config import env, env_int, env_list
from cpms_common.db import make_engine
from cpms_common.symbols import QUOTE, base_of
from cpms_common.timeutil import ms, parse_iso

INTERVALS = {"1m": "minute", "1h": "hour", "1d": "day"}


def _err(status: int, msg: str, example: str | None = None) -> JSONResponse:
    body = {"error": msg}
    if example:
        body["example"] = example
    return JSONResponse(status_code=status, content=body)


def create_app(engine: Engine | None = None) -> FastAPI:
    app = FastAPI(title="quotes-api", version="1.1.0")
    origins = env_list("QUOTES_CORS_ORIGINS", "")
    if origins:
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET"], allow_headers=["*"])
    max_days_1m = env_int("QUOTES_MAX_DAYS_1M", 7)
    state = {"engine": engine}

    def eng() -> Engine:
        if state["engine"] is None:
            state["engine"] = make_engine(env("QUOTES_DB_URL", required=True))
        return state["engine"]

    @app.get("/health")
    def health():
        return {"status": "healthy", "timestamp": datetime.now(UTC).isoformat()}

    @app.get("/currencies")
    def currencies():
        with eng().connect() as c:
            syms = [r[0] for r in c.execute(text("SELECT DISTINCT symbol FROM price_quote ORDER BY 1"))]
        cur = sorted({base_of(s) for s in syms if s.endswith(QUOTE)})
        return {"currencies": cur, "count": len(cur)}

    @app.get("/stats")
    def stats():
        with eng().connect() as c:
            r = c.execute(text("SELECT count(*) n, count(DISTINCT minute) f, count(DISTINCT symbol) s, "
                               "min(minute) a, max(minute) b FROM price_quote")).one()
        return {"total_records": r.n, "total_fetch_sessions": r.f, "total_currencies": r.s,
                "earliest_record": r.a.isoformat() if r.a else None,
                "latest_record": r.b.isoformat() if r.b else None}

    @app.get("/prices")
    def prices(start_time: str | None = Query(None), end_time: str | None = Query(None),
               currencies: str | None = Query(None), interval: str = Query("1m")):
        ex = "/prices?start_time=2024-01-01&end_time=2024-01-02"
        if not start_time or not end_time:
            return _err(400, "Both start_time and end_time parameters are required", ex)
        try:
            a, b = parse_iso(start_time), parse_iso(end_time)
        except ValueError:
            return _err(400, "Invalid datetime format", ex)
        if b <= a:
            return _err(400, "end_time must be after start_time", ex)
        if interval not in INTERVALS:
            return _err(400, "interval must be one of 1m, 1h, 1d")
        if interval == "1m" and b - a > timedelta(days=max_days_1m):
            return _err(400, f"interval=1m allows at most {max_days_1m} days; use interval=1h or 1d")
        filt = [c.strip().upper() for c in currencies.split(",")] if currencies else None
        params: dict = {"a": a, "b": b}
        where = "minute >= :a AND minute <= :b"
        if filt:
            where += " AND symbol = ANY(:syms)"
            params["syms"] = [f"{c}{QUOTE}" for c in filt]
        if interval == "1m":
            sql = f"SELECT symbol, minute AS ts, bid, ask, source FROM price_quote WHERE {where} ORDER BY minute, symbol"
        else:
            unit = INTERVALS[interval]
            # Wert zum Ende jedes Intervalls = letzter Minutenwert im Intervall
            sql = (f"SELECT DISTINCT ON (symbol, date_trunc('{unit}', minute)) symbol, "
                   f"date_trunc('{unit}', minute) AS ts, bid, ask, source FROM price_quote WHERE {where} "
                   f"ORDER BY symbol, date_trunc('{unit}', minute), minute DESC")
        with eng().connect() as c:
            rows = c.execute(text(sql), params).all()
        grouped: OrderedDict[datetime, dict] = OrderedDict()
        for r in sorted(rows, key=lambda r: (r.ts, r.symbol)):
            bid, ask = float(r.bid), float(r.ask)
            grouped.setdefault(r.ts, {})[base_of(r.symbol)] = {
                "price": (bid + ask) / 2, "bid": bid, "ask": ask, "volume_24h": 0, "source": r.source}
        data = [{"fetch_id": ms(t), "timestamp": t.isoformat(), "quotes": q} for t, q in grouped.items()]
        return {"data": data, "metadata": {"start_time": ms(a), "end_time": ms(b), "total_records": len(data),
                                           "currencies_filter": filt}}

    return app


app = None


def get_app() -> FastAPI:  # uvicorn --factory quotes_api.app:get_app
    return create_app()
