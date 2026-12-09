"""HTTP-Schnittstelle CEXE 1.1.0 (specs/cexe_openapi.yml). Port 8099."""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text

from cpms_common.db import make_engine
from cpms_common.logs import setup_logging
from cpms_common.migrate import apply_migrations, find_migrations_dir
from cpms_common.quotes import QuoteReader
from cpms_common.timeutil import utcnow

from . import store
from .config import Settings
from .models import OrderRequest
from .service import ApiError, OrderService

log = logging.getLogger("cexe")


def build_backend(settings: Settings, engine, quotes_engine=None, clock=None):
    if settings.mode == "MOCK":
        from .mock import MockBackend
        b = MockBackend(settings, QuoteReader(quotes_engine or make_engine(settings.quotes_db_url)), clock=clock)
        with engine.begin() as c:
            b.init_balances(c)
        return b
    from .binance import BinanceBackend
    b = BinanceBackend(settings)
    b.load_filters(settings.products)
    return b


def create_app(settings: Settings | None = None, engine=None, quotes_engine=None, backend=None,
               migrate: bool = True, clock=None) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = engine or make_engine(settings.db_url)
    if migrate:
        apply_migrations(engine, find_migrations_dir(__file__))
    backend = backend or build_backend(settings, engine, quotes_engine, clock)
    svc = OrderService(settings, engine, backend)
    app = FastAPI(title="CEXE - Crypto Execution Service", version="1.1.0")
    app.state.service = svc
    log.info("CEXE gestartet im Modus %s", settings.mode)

    @app.exception_handler(ApiError)
    async def _api_err(_req: Request, e: ApiError):
        return JSONResponse(status_code=e.status, content=e.body())

    @app.exception_handler(RequestValidationError)
    async def _val_err(_req: Request, e: RequestValidationError):
        return JSONResponse(status_code=400, content={"error": "Schemaverletzung", "reject_reason": "VALIDATION_ERROR",
                                                      "detail": [str(x.get("msg")) for x in e.errors()]})

    @app.post("/orders")
    def submit(req: OrderRequest):
        return svc.submit(req)

    @app.get("/orders")
    def list_orders(open: str | None = None, hours: int = 24):
        with engine.begin() as c:
            ids = store.list_orders(c, open == "true", hours)
            return {"orders": [store.order_status_body(c, i) for i in ids]}

    @app.get("/orders/{client_order_id}")
    def get_order(client_order_id: str):
        return svc.get(client_order_id)

    @app.delete("/orders/{client_order_id}")
    def cancel_order(client_order_id: str):
        return svc.cancel(client_order_id)

    @app.get("/orders/{client_order_id}/raw")
    def raw(client_order_id: str):
        return svc.raw(client_order_id)

    @app.get("/balances")
    def balances():
        return svc.balances()

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": settings.mode}

    @app.get("/ready")
    def ready():
        problems: list[str] = []
        try:
            with engine.connect() as c:
                c.execute(text("SELECT 1"))
        except Exception as e:  # noqa: BLE001
            problems.append(f"DB cexe: {e}")
        ok, p = backend.ready()
        problems += p
        body = {"ready": not problems, "mode": settings.mode, "problems": problems, "as_of": utcnow().isoformat()}
        return JSONResponse(status_code=200 if not problems else 503, content=body)

    @app.get("/config")
    def config():
        return settings.public()

    return app


def get_app() -> FastAPI:   # uvicorn --factory cexe.api:get_app
    setup_logging("cexe")
    return create_app()
