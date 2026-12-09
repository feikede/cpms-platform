"""Einstieg fuer das Docker-Image: `cpms api` oder `cpms worker`."""
from __future__ import annotations

import sys

import httpx
import uvicorn

from cpms_common.db import make_engine
from cpms_common.logs import setup_logging
from cpms_common.migrate import apply_migrations, find_migrations_dir

from .execution.cexe_client import CexeClient
from .settings import Settings


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "api"
    if cmd == "api":
        uvicorn.run("cpms.api.app:get_app", factory=True, host="0.0.0.0", port=8098, proxy_headers=True)
    elif cmd == "worker":
        setup_logging("cpms-worker")
        s = Settings.from_env()
        eng = make_engine(s.db_url)
        apply_migrations(eng, find_migrations_dir(__file__))
        from .worker.main import Worker
        tax = httpx.Client(base_url=s.tax_ledger_url, timeout=10) if s.tax_ledger_url else None
        Worker(s, eng, make_engine(s.quotes_db_url), CexeClient(s.cexe_url, timeout=s.cexe_timeout_sec), tax).run_forever()
    elif cmd == "migrate":
        setup_logging("cpms")
        s = Settings.from_env()
        print(apply_migrations(make_engine(s.db_url), find_migrations_dir(__file__)))
    else:
        raise SystemExit(f"unbekannt: {cmd} (api | worker | migrate)")
