"""Ein Kursabruf: bid/ask aller Symbole fuer die aktuelle Minute speichern und beenden.

- Ein Sammelaufruf bookTicker fuer alle Symbole (inkl. BNBUSDC und EURUSDC).
- Plausibilitaet bid > 0, ask >= bid; Unplausibles wird nur protokolliert.
- Bis zu 3 Versuche, hoechstens 40 s insgesamt; danach bleibt die Minute leer (nichts erfinden).
- Advisory-Lock gegen Doppellaeufe zusaetzlich zu flock im crontab.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.engine import Engine

from cpms_common.timeutil import floor_minute, utcnow

from .binance import BinancePublic
from .store import insert_rows, is_plausible, log_run

log = logging.getLogger(__name__)
FETCH_LOCK = 4_242_001


def fetch_once(engine: Engine, api: BinancePublic, symbols: list[str], *,
               now: Callable[[], datetime] = utcnow, max_attempts: int = 3, budget_sec: float = 40.0,
               sleep: Callable[[float], None] = time.sleep) -> int:
    started = now()
    with engine.connect() as lock_conn:
        got = lock_conn.execute(text("SELECT pg_try_advisory_lock(:id)"), {"id": FETCH_LOCK}).scalar()
        if not got:
            log.warning("Abruf laeuft bereits, beende mich")
            return 0
        try:
            last_err = ""
            for attempt in range(1, max_attempts + 1):
                try:
                    tickers = api.book_tickers(symbols)
                    fetched = now()
                    minute = floor_minute(fetched)
                    rows = []
                    for t in tickers:
                        if not is_plausible(t.bid, t.ask):
                            log.error("unplausibel %s bid=%s ask=%s", t.symbol, t.bid, t.ask)
                            continue
                        rows.append({"symbol": t.symbol, "minute": minute, "bid": t.bid, "ask": t.ask,
                                     "source": "ticker", "fetched_at": fetched})
                    with engine.begin() as c:
                        n = insert_rows(c, rows)
                    missing = set(symbols) - {r["symbol"] for r in rows}
                    if missing:
                        log.warning("ohne Kurs: %s", sorted(missing))
                    log_run(engine, "fetch", started, now(), True, n)
                    return n
                except Exception as e:  # noqa: BLE001 - jeder Fehler fuehrt zu Wiederholung
                    last_err = f"{type(e).__name__}: {e}"
                    log.warning("Versuch %s fehlgeschlagen: %s", attempt, last_err)
                    elapsed = (now() - started).total_seconds()
                    pause = min(2 ** attempt, max(0.0, budget_sec - elapsed - 10))
                    if attempt == max_attempts or elapsed + pause > budget_sec:
                        break
                    sleep(pause)
            log_run(engine, "fetch", started, now(), False, 0, last_err)
            return 0
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": FETCH_LOCK})
            lock_conn.commit()
