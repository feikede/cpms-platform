"""Postausgang an tax_ledger: sendet TradeExecutions idempotent, wiederholt mit Backoff.

Die Meldung darf den Handel nie aufhalten. Doppelte Meldungen sind unschaedlich (tax_ledger dedupliziert
ueber exchange + trade_id). MOCK-Fills landen nie im Postausgang (Pruefung beim Einstellen + DB-Constraint),
tax_ledger lehnt sie zusaetzlich ab.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

import httpx
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .. import repo
from ..execution.cexe_client import CexeClient

log = logging.getLogger("cpms.outbox")
BACKOFF = [10, 30, 60, 300, 900, 1800]


def dispatch(engine: Engine, http: httpx.Client | None, cexe: CexeClient, now: datetime, alert_after_sec: int = 3600,
             batch: int = 50) -> int:
    if http is None:
        return 0
    with engine.connect() as c:
        rows = c.execute(text("SELECT * FROM outbox WHERE sent_at IS NULL AND NOT dead AND next_attempt_at <= :n "
                              "ORDER BY id LIMIT :b"), {"n": now, "b": batch}).all()
    sent = 0
    for r in rows:
        payload = dict(r.payload)
        if "raw" not in payload and payload.get("client_order_id"):
            try:
                rr = cexe.raw(payload["client_order_id"])
                if rr.status_code == 200:
                    payload["raw"] = rr.body.get("responses", [])
            except Exception as e:  # noqa: BLE001 - Rohdaten sind optional, Versand nicht blockieren
                log.warning("Rohdaten nicht ladbar: %s", e)
        err = None
        try:
            resp = http.post("/v1/executions", json=payload)
            if resp.status_code in (200, 201, 409):
                with engine.begin() as c:
                    c.execute(text("UPDATE outbox SET sent_at=:n, attempts=attempts+1, last_error=NULL WHERE id=:i"),
                              {"n": now, "i": r.id})
                sent += 1
                continue
            if resp.status_code == 422:
                with engine.begin() as c:
                    c.execute(text("UPDATE outbox SET dead=true, attempts=attempts+1, last_error=:e WHERE id=:i"),
                              {"e": resp.text[:500], "i": r.id})
                    repo.alert(c, "ERROR", "TAX_LEDGER_REJECTED", f"tax_ledger lehnt {r.dedupe_key} ab: {resp.text[:200]}",
                               {"dedupe_key": r.dedupe_key})
                continue
            err = f"{resp.status_code}: {resp.text[:300]}"
        except httpx.HTTPError as e:
            err = str(e)
        delay = BACKOFF[min(r.attempts, len(BACKOFF) - 1)]
        with engine.begin() as c:
            c.execute(text("UPDATE outbox SET attempts=attempts+1, last_error=:e, next_attempt_at=:t WHERE id=:i"),
                      {"e": err, "t": now + timedelta(seconds=delay), "i": r.id})
    with engine.begin() as c:
        old = c.execute(text("SELECT count(*) FROM outbox WHERE sent_at IS NULL AND NOT dead AND created_at < :t"),
                        {"t": now - timedelta(seconds=alert_after_sec)}).scalar()
        if old:
            repo.alert(c, "WARN", "OUTBOX_STUCK", f"{old} Meldungen an tax_ledger seit > 1 h ungesendet",
                       dedupe_key="outbox_stuck")
    return sent
