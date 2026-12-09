"""Bestandsabgleich gegen CEXE /balances (Fachkonzept "Bestandsabgleich").

CPMS korrigiert nie automatisch: Abweichung -> Produkt sperren + Alarm; Freigabe durch einen Menschen.
USDC: Boersenbestand ist die Wahrheit. BNB: nur Mindestbestand pruefen (Hinweis), nie kaufen.
"""
from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Engine

from cpms_common.quotes import QuoteReader
from cpms_common.symbols import FEE_ASSET, QUOTE, to_binance
from cpms_common.timeutil import parse_iso

from .. import repo
from ..execution.cexe_client import CexeClient, CexeTimeout, CexeUnreachable
from ..execution.orders import OrderManager
from ..params import load_params

log = logging.getLogger("cpms.reconcile")


def reconcile(engine: Engine, cexe: CexeClient, om: OrderManager, quotes: QuoteReader, symbols: list[str],
              now: datetime) -> bool:
    om.poll_open()      # 1. offene Orders aktualisieren, neue Fills buchen
    try:
        r = cexe.balances()
    except (CexeTimeout, CexeUnreachable) as e:
        return _failed(engine, now, f"CEXE nicht erreichbar: {e}")
    if r.status_code != 200:
        return _failed(engine, now, f"/balances {r.status_code}")
    bal = {k: Decimal(v) for k, v in (r.body.get("balances") or {}).items()}
    holds = {k: Decimal(v) for k, v in (r.body.get("holds") or {}).items()}
    as_of = parse_iso(r.body["as_of"]) if r.body.get("as_of") else now
    ok = True
    with engine.begin() as c:
        last_fill = c.execute(text("SELECT max(booked_at) FROM fills")).scalar()
        if last_fill and as_of < last_fill.replace(microsecond=0):
            return _failed_c(c, now, "Bestand aelter als letzter gebuchter Fill")
        p = load_params(c)
        busy = {r_.symbol for r_ in c.execute(text("SELECT DISTINCT symbol FROM orders WHERE NOT finalized"))}
        dust = repo.kv_get(c, "dust", {}) or {}
        drift_max = Decimal(0)
        for sym in symbols:
            if sym in busy:
                continue      # Bestand und Buchung laufen kurz auseinander
            expected = Decimal(c.execute(text(
                "SELECT coalesce(sum(qty),0) FROM positions WHERE symbol=:s AND state IN "
                "('ENTRY_PENDING','OPEN','EXIT_PENDING','ERROR')"), {"s": sym}).scalar())
            expected += Decimal(dust.get(sym, "0"))
            actual = bal.get(sym, Decimal(0))
            diff = actual - expected
            q = quotes.latest(to_binance(sym))
            price = q.bid if q else Decimal(0)
            tol_qty = (p.dust_limit_usdc / price) if price > 0 else Decimal("0.00000001")
            if expected > 0:
                drift_max = max(drift_max, abs(diff) / expected * 100)
            if diff != 0:
                for pos in c.execute(text("SELECT id, qty FROM positions WHERE symbol=:s AND state='OPEN'"), {"s": sym}):
                    repo.event(c, pos.id, "RECONCILED", {"db_qty": str(pos.qty), "exchange_qty": str(actual),
                                                          "drift_pct": str((abs(diff) / expected * 100) if expected else 0)})
            if abs(diff) <= tol_qty:
                continue
            ok = False
            side = "mehr" if diff > 0 else "weniger"
            repo.lock_product(c, sym, f"Abgleich: Boerse hat {side} als gebucht ({actual} vs {expected})")
        acct = {"balances": {k: str(v) for k, v in bal.items()}, "holds": {k: str(v) for k, v in holds.items()},
                "as_of": as_of.isoformat()}
        repo.kv_set(c, "account", acct)
        # BNB-Mindestbestand: nur Hinweis, Rainer kauft selbst nach
        bnb_q = quotes.latest(to_binance(FEE_ASSET))
        if bnb_q is not None:
            bnb_val = bal.get(FEE_ASSET, Decimal(0)) * bnb_q.mid
            if bnb_val < p.min_bnb_usdc:
                repo.alert(c, "WARN", "BNB_LOW", f"BNB-Bestand {bnb_val:.2f} USDC < {p.min_bnb_usdc} USDC - "
                           "bitte BNB nachkaufen (Gebuehren)", {"bnb": str(bal.get(FEE_ASSET, 0))}, dedupe_key="bnb_low")
        repo.kv_set(c, "last_reconcile", {"ts": now.isoformat(), "ok": ok, "drift_pct": str(drift_max),
                                          "usdc": str(bal.get(QUOTE, 0))})
        repo.kv_set(c, "reconcile_requested", False)
    log.info("Abgleich %s", "ok" if ok else "mit Abweichung")
    return ok


def _failed(engine: Engine, now: datetime, msg: str) -> bool:
    with engine.begin() as c:
        return _failed_c(c, now, msg)


def _failed_c(c, now: datetime, msg: str) -> bool:
    repo.kv_set(c, "last_reconcile", {"ts": now.isoformat(), "ok": False, "error": msg})
    repo.alert(c, "ERROR", "RECONCILE_FAILED", msg, dedupe_key="reconcile_failed")
    return False
