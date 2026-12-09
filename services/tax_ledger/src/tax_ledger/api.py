"""HTTP-API von tax_ledger (Port 8000). Spec: specs/tax_ledger_openapi.yml (aus dieser App erzeugt)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from cpms_common.config import env
from cpms_common.db import make_engine
from cpms_common.logs import setup_logging
from cpms_common.migrate import apply_migrations, find_migrations_dir
from cpms_common.quotes import QuoteReader
from cpms_common.timeutil import iso, utcnow

from .service import Ledger, Rejected
from .valuation import Valuer


class ExecutionIn(BaseModel):
    exchange: str
    account_id: str
    trade_id: str
    order_id: str | None = None
    client_order_id: str | None = None
    executed_at: datetime
    ts_source: str | None = None
    symbol: str
    side: Literal["BUY", "SELL"]
    base_asset: str
    quote_asset: str
    base_quantity: str
    quote_quantity: str
    execution_price: str
    fee_asset: str | None = None
    fee_quantity: str | None = "0"
    source: str | None = None
    raw: list | None = None
    # nur bei manuellen Buchungen (z. B. BNB-Nachkauf), sonst bewertet tax_ledger selbst
    gross_value_eur: str | None = None
    fee_value_eur: str | None = None


class MovementIn(BaseModel):
    movement_type: str
    asset: str
    quantity: str
    occurred_at: datetime
    account_id: str
    origin: str | None = None
    destination: str | None = None
    reference: str | None = None
    tx_hash: str | None = None
    network: str | None = None
    value_eur: str | None = Field(default=None, description="Anschaffungskosten bzw. EUR-Wert")
    acquired_at: datetime | None = None
    note: str | None = None


def create_app(engine=None, quotes_engine=None, migrate: bool = True) -> FastAPI:
    engine = engine or make_engine(env("TAX_LEDGER_DB_URL", required=True))
    if quotes_engine is None and env("QUOTES_DB_URL"):
        quotes_engine = make_engine(env("QUOTES_DB_URL"))
    if migrate:
        apply_migrations(engine, find_migrations_dir(__file__))
    ledger = Ledger(engine, Valuer(QuoteReader(quotes_engine) if quotes_engine else None))
    app = FastAPI(title="tax_ledger", version="0.1.0")

    @app.exception_handler(Rejected)
    async def _rej(_r: Request, e: Rejected):
        return JSONResponse(status_code=e.status, content={"error": e.code, "detail": e.msg})

    @app.get("/health")
    def health():
        return {"status": "ok", "time": iso(utcnow())}

    @app.post("/v1/executions")
    def post_execution(e: ExecutionIn):
        src = "MANUAL" if (e.source or "").upper() == "MANUAL" else "CPMS"
        status, body = ledger.add_execution(e.model_dump(), source=src)
        return JSONResponse(status_code=status, content=body)

    @app.get("/v1/executions")
    def list_executions(year: int | None = None):
        from sqlalchemy import text
        sql = "SELECT * FROM trade_executions"
        p = {}
        if year:
            sql += " WHERE extract(year FROM executed_at AT TIME ZONE 'Europe/Berlin')=:y"
            p["y"] = year
        with engine.connect() as c:
            rows = [dict(r._mapping) for r in c.execute(text(sql + " ORDER BY executed_at DESC LIMIT 2000"), p)]
        return {"executions": [_jsonable(r) for r in rows]}

    @app.post("/v1/movements", status_code=201)
    def post_movement(m: MovementIn):
        return ledger.add_movement(m.model_dump())

    @app.get("/v1/movements")
    def list_movements():
        from sqlalchemy import text
        with engine.connect() as c:
            rows = [dict(r._mapping) for r in c.execute(text("SELECT * FROM asset_movements ORDER BY occurred_at DESC"))]
        return {"movements": [_jsonable(r) for r in rows]}

    @app.post("/v1/recalculate")
    def recalc():
        return ledger.recalculate()

    @app.get("/v1/lots")
    def lots(open_only: bool = True):
        from sqlalchemy import text
        ledger.recalculate()
        sql = "SELECT * FROM tax_lots" + (" WHERE remaining_quantity > 0" if open_only else "")
        with engine.connect() as c:
            return {"lots": [_jsonable(dict(r._mapping)) for r in c.execute(text(sql + " ORDER BY asset, acquired_at"))]}

    @app.get("/v1/disposals")
    def disposals(year: int):
        from sqlalchemy import text
        ledger.recalculate()
        with engine.connect() as c:
            rows = c.execute(text("SELECT * FROM tax_disposals WHERE tax_year=:y ORDER BY disposed_at"), {"y": year})
            return {"disposals": [_jsonable(dict(r._mapping)) for r in rows]}

    @app.get("/v1/balances")
    def balances(at: datetime | None = None):
        return ledger.balances_at(at or utcnow())

    @app.get("/v1/reports/{year}/summary")
    def summary(year: int):
        return ledger.summary(year)

    @app.get("/v1/reports/{year}/export")
    def export(year: int):
        data = ledger.export_zip(year)
        return Response(content=data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="tax-report-DE-{year}.zip"'})

    return app


def _jsonable(r: dict) -> dict:
    from decimal import Decimal

    from cpms_common.decimals import fmt
    return {k: (iso(v) if isinstance(v, datetime) else fmt(v) if isinstance(v, Decimal) else
                str(v) if v is not None and not isinstance(v, (int, float, str, bool, list, dict)) else v)
            for k, v in r.items()}


def get_app() -> FastAPI:
    setup_logging("tax-ledger")
    return create_app()
