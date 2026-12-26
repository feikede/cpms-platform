"""Erster Gesamttest (Fachkonzept): CSIG/RANDOM gegen CEXE/MOCK, alles in einem Prozess.

Kursreihe synthetisch (deterministisch): 40 Tage Stundenwerte als Historie, danach Minutenkurse.
Simuliert werden mehrere Stunden: erst Anstieg, dann ein scharfer Rueckgang, damit Stops nachziehen und ausloesen.
Geprueft wird die ganze Kette ohne echtes Geld:
- Signale kommen an, werden geprueft und mit Grund angenommen oder abgelehnt
- Kaeufe fuehren zu Positionen mit Anfangsstop, Stops ziehen nach und loesen Verkaeufe aus
- Wiederholte Signale/Orders erzeugen keine Doppelbuchungen
- Bestandsabgleich gegen das MOCK-Konto ohne Abweichung
- Neustart des Workers (Deploy) verliert nichts
- MOCK-Fills landen nie im Postausgang an tax_ledger
"""
from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from cexe.api import create_app as cexe_app
from cexe.config import Settings as CexeSettings
from cexe.models import ProductRules
from cpms.api.app import create_app as cpms_app
from cpms.execution.cexe_client import CexeClient
from cpms.settings import Settings as CpmsSettings
from cpms.worker.main import Worker
from cpms_common.db import make_engine
from cpms_common.quotes import QuoteReader
from cpms_common.testing import put_quotes_bulk, quotes_engine
from csig.framework import Runner, SystemConfig
from csig.systems.random_system import RandomSystem

pytestmark = pytest.mark.e2e

START = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)          # Beginn der Simulation
BASE = {"BTCUSDC": 90000.0, "ETHUSDC": 3000.0, "SOLUSDC": 150.0, "BNBUSDC": 600.0, "EURUSDC": 1.08}
REASONS = {"DUPLICATE", "STALE_SIGNAL", "VETOED", "LOW_CONVICTION", "UNKNOWN_SYMBOL", "TRADING_DISABLED", "RISK_HALT",
           "PRICE_STALE", "FEED_DEAD", "SPREAD_TOO_WIDE", "BTC_TREND_GATE_VETO", "BTC_TREND_GATE_UNAVAILABLE",
           "LONG_TREND_GATE_VETO", "LONG_TREND_GATE_UNAVAILABLE", "COOLDOWN", "BASKET_CONFLICT", "MAX_POSITIONS",
           "WEIGHT_CAP", "RISK_BUDGET", "INSUFFICIENT_USDC", "BELOW_MIN_ORDER", "TARGET_REACHED", "NO_POSITION",
           "POSITION_BUSY", "EXEC_ERROR", "CHURN_LIMIT"}


def price(sym: str, t: datetime, rng: random.Random) -> float:
    """Ruhiger Aufwaertstrend in der Historie; ab START+3h faellt ETH/SOL kraeftig."""
    h = (t - START).total_seconds() / 3600
    base = BASE[sym]
    if sym == "EURUSDC":
        return base
    trend = 0.0004 * h                                   # ~ +1 % / Tag
    wave = 0.006 * math.sin(h / 3.0) + 0.004 * math.sin(h * 1.7)
    noise = rng.gauss(0, 0.0015)
    crash = 0.0
    if sym in ("ETHUSDC", "SOLUSDC") and h > 3:
        crash = -0.06 * min(1.0, (h - 3) / 1.5)          # -6 % in 90 min
    return base * math.exp(trend + wave + noise + crash)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def seed_history(qe, rng):
    rows = []
    # 40 Tage Stundenschlusskurse (kline) bis 24 h vor START
    t = START - timedelta(days=40)
    while t < START - timedelta(hours=24):
        for s in BASE:
            p = Decimal(str(round(price(s, t, rng), 6)))
            rows.append((s, t + timedelta(minutes=59), p, p, "kline"))
        t += timedelta(hours=1)
    # letzte 24 h minuetlich (ticker)
    t = START - timedelta(hours=24)
    while t < START:
        rows += minute_rows(t, rng)
        t += timedelta(minutes=1)
    put_quotes_bulk(qe, rows)


def minute_rows(t, rng):
    out = []
    for s in BASE:
        mid = price(s, t, rng)
        half = mid * 0.00005
        out.append((s, t, Decimal(str(round(mid - half, 6))), Decimal(str(round(mid + half, 6))), "ticker"))
    return out


@pytest.fixture
def system(make_db):
    rng = random.Random(7)
    qe = quotes_engine(make_db("quotes"))
    seed_history(qe, rng)
    clock = Clock(START)
    cexe_settings = CexeSettings(mode="MOCK", products={
        "BTC-USDC": ProductRules("BTC-USDC", Decimal("0.00001"), Decimal("5")),
        "ETH-USDC": ProductRules("ETH-USDC", Decimal("0.0001"), Decimal("5")),
        "SOL-USDC": ProductRules("SOL-USDC", Decimal("0.001"), Decimal("5"))},
        mock_start_balances={"USDC": Decimal("5000"), "BNB": Decimal("1")}, mock_seed=11,
        mock_fault_lost_response=0.1)                     # Fehler einstreuen: verlorene Antworten
    cexe = TestClient(cexe_app(cexe_settings, engine=make_engine(make_db("cexe")), quotes_engine=qe, clock=clock))
    cpms_db = make_engine(make_db("cpms"))
    s = CpmsSettings(db_url="", quotes_db_url="", reconcile_every_sec=300, nav_every_sec=60, tax_ledger_url=None)
    api = TestClient(cpms_app(s, engine=cpms_db, quotes_engine=qe, clock=clock))
    worker = Worker(s, cpms_db, qe, CexeClient(client=cexe), None, clock=clock)
    runner = Runner([(SystemConfig("RANDOM", "random", instruments=["BTC", "ETH", "SOL"], ttl_sec=120),
                      RandomSystem("RANDOM", p=0.08, seed=3))], QuoteReader(qe), api, clock=clock, sleep=lambda s: None)
    return {"qe": qe, "rng": rng, "clock": clock, "cexe": cexe, "api": api, "worker": worker, "runner": runner,
            "db": cpms_db, "settings": s}


def simulate(sys_, minutes: int, restart_at: int | None = None):
    clock, rng = sys_["clock"], sys_["rng"]
    t0 = clock.t.replace(second=0)
    for i in range(minutes):
        m = t0 + timedelta(minutes=i)
        put_quotes_bulk(sys_["qe"], minute_rows(m, rng))
        clock.t = m + timedelta(seconds=5)
        sys_["runner"].run_once()
        for k in range(3):
            clock.t = m + timedelta(seconds=10 + 15 * k)
            sys_["worker"].tick()
        if restart_at is not None and i == restart_at:
            # "Deploy": neuer Worker-Prozess, gleiche Datenbanken
            s = sys_["settings"]
            sys_["worker"] = Worker(s, sys_["db"], sys_["qe"], CexeClient(client=sys_["cexe"]), None, clock=clock)


def test_random_against_mock(system):
    api, db = system["api"], system["db"]
    simulate(system, 6 * 60, restart_at=150)

    sigs = api.get("/v1/signals", params={"since": "2026-11-30T00:00:00Z"}).json()["signals"]
    assert len(sigs) > 50
    statuses = {s["status"] for s in sigs}
    assert "ACCEPTED" in statuses and "REJECTED" in statuses
    assert all(s["status"] != "PENDING" for s in sigs[5:])            # alle bis auf die juengsten entschieden
    for s in sigs:
        if s["status"] == "REJECTED":
            assert s["reason_code"] in REASONS, s
    # Doppelte Signale
    first = sigs[-1]
    dup = api.post("/v1/signals", json={"signal_id": first["signal_id"], "signal_ts": first["signal_ts"],
                                        "symbol": first["symbol"], "side": "LONG"})
    assert dup.status_code == 200 and dup.json()["status"] == "DUPLICATE"

    with db.connect() as c:
        pos = c.execute(text("SELECT * FROM positions WHERE state <> 'CANCELLED'")).all()
        assert len(pos) >= 2
        for p in pos:
            assert p.initial_stop_price < p.avg_entry_price or p.state == "CLOSED"
        # Einheiten beim Einstieg (Fehler v0.1.0: r_unit war Gesamtrisiko, sigma_bar war S ueber 12 h)
        opened = [r.payload for r in c.execute(text("SELECT payload FROM position_events WHERE event_type='OPENED'"))]
        assert opened
        for ev in opened:
            E, stop, r_unit = Decimal(ev["avg_entry_price"]), Decimal(ev["stop_price"]), Decimal(ev["r_unit"])
            assert abs(r_unit - (E - stop)) < Decimal("0.000001"), ev              # USDC je Stueck
            assert Decimal("1.499") <= Decimal(ev["stop_distance_pct"]) <= Decimal("8.001"), ev
            assert abs(Decimal(ev["r_usdc"]) - Decimal(ev["qty"]) * r_unit) < Decimal("0.0001"), ev
            assert Decimal(ev["r_usdc"]) <= Decimal("5000") * Decimal("0.005") * Decimal("1.01"), ev  # <= 0,5 % Equity
            assert Decimal("0.0001") < Decimal(ev["sigma_bar"]) < Decimal("0.005"), ev   # je Minute, nicht 12 h
        # Nachkauf nur mit Stop auf dem neuen Break-even (E x 1,0025)
        topups = [r.payload for r in c.execute(text("SELECT payload FROM position_events WHERE event_type='TOPPED_UP'"))]
        for ev in topups:
            assert Decimal(ev["stop_price"]) >= Decimal(ev["avg_entry_price"]) * Decimal("1.00249"), ev
        assert c.execute(text("SELECT count(*) FROM signals WHERE internal_reason='TOPUP_BREAKEVEN'")).scalar() > 0
        events ={r.event_type for r in c.execute(text("SELECT DISTINCT event_type FROM position_events"))}
        assert {"OPENED", "STOP_RAISED", "EXIT_TRIGGERED", "CLOSED"} <= events, events
        closed = [p for p in pos if p.state == "CLOSED"]
        assert closed and all(p.exit_reason for p in closed)
        assert any(p.exit_reason in ("STOP_LOSS", "TRAILING_STOP", "BREAKEVEN_STOP") for p in closed)
        # keine Doppelbuchungen: jeder MOCK-Fill genau einmal
        n_fills = c.execute(text("SELECT count(*) FROM fills")).scalar()
        n_unique = c.execute(text("SELECT count(DISTINCT exchange_trade_id) FROM fills")).scalar()
        assert n_fills == n_unique > 0
        # MOCK nie an tax_ledger
        assert c.execute(text("SELECT count(*) FROM outbox")).scalar() == 0
        # nie zwei aktive Positionen je Coin (Index garantiert), Orders alle abgeschlossen
        assert c.execute(text("SELECT count(*) FROM orders WHERE NOT finalized AND status NOT IN "
                              "('NEW','SUBMITTED','UNKNOWN')")).scalar() == 0
    cexe_fills = sum(len(o["fills"]) for o in system["cexe"].get("/orders", params={"hours": 24 * 30}).json()["orders"])
    assert cexe_fills == n_fills

    # Bestandsabgleich gegen MOCK-Konto ohne Abweichung
    assert api.post("/v1/control/reconcile").status_code == 202
    system["worker"].tick()
    st = api.get("/v1/state").json()
    alerts = api.get("/v1/alerts", params={"since": "2026-11-30T00:00:00Z"}).json()["alerts"]
    assert not [a for a in alerts if a["code"] in ("PRODUCT_LOCKED", "FILL_MISMATCH", "EXIT_REJECTED")], alerts
    with db.connect() as c:
        rec = c.execute(text("SELECT value FROM kv WHERE key='last_reconcile'")).scalar()
    assert rec["ok"] is True, rec
    assert Decimal(st["nav"]["nav"]) > Decimal("4500")
    assert api.get("/v1/metrics").text.startswith("cpos_")
    retro = api.get("/v1/trades/retro", params={"start_date": "2026-11-30", "end_date": "2026-12-02"}).json()
    assert retro["schema_version"] == "cpos.trade-retro.v1" and retro["summary"]["trades"] == len(closed)


def test_topup_sets_stop_to_new_breakeven(system):
    """Nachkauf durch die ganze Kette: ohne Gewinn abgelehnt, nach +2 % erlaubt mit Stop auf dem neuen Break-even."""
    api, db, clock, worker = system["api"], system["db"], system["clock"], system["worker"]
    mids = {s: Decimal(str(round(price(s, START, random.Random(1)), 2))) for s in BASE}

    def minute(i: int, factor: str, signal: bool = False) -> None:
        m = START + timedelta(minutes=i)
        put_quotes_bulk(system["qe"], [(s, m, v * Decimal(factor), v * Decimal(factor) * Decimal("1.0001"), "ticker")
                                       for s, v in mids.items()])
        clock.t = m + timedelta(seconds=5)
        if signal:
            r = api.post("/v1/signals", json={"signal_id": f"t{i}", "signal_ts": m.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                              "symbol": "ETH", "side": "LONG"})
            assert r.status_code in (200, 202), r.text
        for k in range(3):
            clock.t = m + timedelta(seconds=10 + 15 * k)
            worker.tick()

    def signal(i: int):
        with db.connect() as c:
            return c.execute(text("SELECT * FROM signals WHERE signal_id=:s"), {"s": f"t{i}"}).one()

    minute(0, "1", signal=True)
    assert signal(0).status == "ACCEPTED", signal(0)
    for i in range(1, 35):
        minute(i, "1")
    minute(35, "1", signal=True)
    # Budget schon verbraucht (ASSET_RISK) oder Break-even passt nicht: nach aussen gleicher Grund
    assert (signal(35).status, signal(35).reason_code) == ("REJECTED", "RISK_BUDGET")
    assert signal(35).internal_reason in ("ASSET_RISK", "TOPUP_BREAKEVEN")
    for i in range(36, 56):
        minute(i, str(1 + Decimal(i - 35) / 1000))               # +0,1 % je Minute, alle Coins
    minute(56, "1.02", signal=True)
    assert signal(56).status == "ACCEPTED", signal(56)
    with db.connect() as c:
        pos = c.execute(text("SELECT * FROM positions WHERE symbol='ETH'")).one()
        assert c.execute(text("SELECT count(*) FROM position_events WHERE event_type='TOPPED_UP'")).scalar() == 1
    assert pos.state == "OPEN" and pos.stop_kind == "BREAKEVEN"
    assert abs(pos.stop_price / pos.avg_entry_price - Decimal("1.0025")) < Decimal("0.000001")
    assert pos.stop_price < mids["ETHUSDC"] * Decimal("1.02")
