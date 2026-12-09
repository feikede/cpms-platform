"""Liefert die statische Web-App aus. Die App ruft die tax_ledger-API relativ unter ./api/ auf
(NGINX: /tax/ -> tax-ledger-ui, /tax/api/ -> tax-ledger). Anmeldung macht der Apache des Hosts."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

STATIC = Path(__file__).parent / "static"


def create_app() -> FastAPI:
    app = FastAPI(title="tax_ledger UI", docs_url=None, redoc_url=None)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
