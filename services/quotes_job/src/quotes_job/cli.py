"""Einstiegspunkte fuer cron (siehe crontab)."""
from __future__ import annotations

import argparse
import logging
import sys

from cpms_common.config import env, env_list
from cpms_common.db import make_engine
from cpms_common.logs import setup_logging
from cpms_common.migrate import apply_migrations, find_migrations_dir

from . import backfill, fetch, recalibrate
from .binance import DEFAULT_BASE_URL, BinancePublic

DEFAULT_SYMBOLS = "BTCUSDC,ETHUSDC,SOLUSDC,BNBUSDC,EURUSDC"
log = logging.getLogger("quotes_job")


def _engine():
    return make_engine(env("QUOTES_DB_URL", required=True), pool_size=2)


def _api() -> BinancePublic:
    return BinancePublic(base_url=env("BINANCE_BASE_URL", DEFAULT_BASE_URL))


def _symbols() -> list[str]:
    syms = env_list("SYMBOLS", DEFAULT_SYMBOLS)
    # BNBUSDC (Gebuehren) und EURUSDC (Euro-Umrechnung) werden immer abgerufen
    for must in ("BNBUSDC", "EURUSDC"):
        if must not in syms:
            syms.append(must)
    return syms


def migrate_main() -> None:
    setup_logging("quotes-job")
    applied = apply_migrations(_engine(), find_migrations_dir(__file__, env("MIGRATIONS_DIR")))
    log.info("Migrationen: %s", applied or "keine neuen")


def fetch_main() -> None:
    setup_logging("quotes-job")
    n = fetch.fetch_once(_engine(), _api(), _symbols())
    log.info("fetch: %s Zeilen", n)


def backfill_main() -> None:
    setup_logging("quotes-job")
    p = argparse.ArgumentParser()
    p.add_argument("--hours", type=int, default=24)
    p.add_argument("--initial-days", type=int, default=180)
    p.add_argument("--min-days", type=int, default=90)
    a = p.parse_args()
    eng, api, syms = _engine(), _api(), _symbols()
    n1 = backfill.initial_history(eng, api, syms, days=a.initial_days, min_days=a.min_days)
    n2 = backfill.fill_gaps(eng, api, syms, hours=a.hours)
    log.info("backfill: Historie %s, Luecken %s Zeilen", n1, n2)


def recalibrate_main() -> None:
    setup_logging("quotes-job")
    sys.exit(recalibrate.run(env("CPMS_RECAL_DB_URL")))
