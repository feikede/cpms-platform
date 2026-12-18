"""CSIG-Rahmen (Fachkonzept "CSIG: Rahmen fuer Signalsysteme").

Je Lauf (Standard jede Minute, je System einstellbar):
1. jedes aktive System mit Laufzeitpunkt und seiner Instrumentenliste aufrufen,
2. das System liest Kurse (nur lesend) und liefert 0..n Signale,
3. jedes Signal per POST /v1/signals an CPMS (cpos-api:8098) senden,
4. Antworten/Fehler protokollieren. Ein fehlerhaftes/langsames System bricht nur seinen eigenen Lauf ab.

signal_id ist deterministisch aus System, Symbol und Minute -> Wiederholungen erkennt CPMS als DUPLICATE.

basket_id = Gruppe von Signalsystemen (z. B. RANDOM), name = Auspraegung (z. B. random60, random120).
Fehlt basket_id in csig.yaml, gilt name. CSIG sendet basket_id im POST /v1/signals mit; CPMS speichert das
Feld nur (Baskets sind in der CPMS-API deprecated, keine Basket-Logik).
"""
from __future__ import annotations

import concurrent.futures as cf
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

import httpx
import yaml

from cpms_common.config import env
from cpms_common.db import make_engine
from cpms_common.logs import setup_logging
from cpms_common.quotes import QuoteReader
from cpms_common.timeutil import floor_minute, iso, utcnow

log = logging.getLogger("csig")


@dataclass
class Signal:
    symbol: str
    side: str = "LONG"
    metrics: dict | None = None
    notes: str | None = None
    validation: str | None = None


@dataclass
class SystemConfig:
    name: str
    kind: str
    enabled: bool = True
    interval_sec: int = 60
    instruments: list[str] = field(default_factory=lambda: ["BTC", "ETH", "SOL"])
    ttl_sec: int = 120
    timeout_sec: float = 20.0
    params: dict = field(default_factory=dict)
    basket_id: str | None = None

    def __post_init__(self) -> None:
        if not self.basket_id:
            self.basket_id = self.name


@dataclass
class RunContext:
    run_ts: datetime
    quotes: QuoteReader


class SignalSystem(Protocol):
    name: str

    def evaluate(self, ctx: RunContext, instruments: list[str]) -> list[Signal]: ...


def signal_id(system: str, symbol: str, minute: datetime) -> str:
    return f"{system}-{symbol}-{minute:%Y%m%dT%H%MZ}"


def build_system(cfg: SystemConfig) -> SignalSystem:
    if cfg.kind == "random":
        from .systems.random_system import RandomSystem
        return RandomSystem(cfg.name, **cfg.params)
    if cfg.kind == "trend":
        from .systems.trend_system import TrendSystem
        return TrendSystem(cfg.name, **cfg.params)
    raise ValueError(f"unbekanntes Signalsystem: {cfg.kind}")


def load_config(path: str) -> list[SystemConfig]:
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    out = []
    for s in data.get("systems", []):
        out.append(SystemConfig(name=s["name"], kind=s.get("kind", s["name"].lower()), enabled=s.get("enabled", True),
                                basket_id=s.get("basket_id") or s["name"],
                                interval_sec=int(s.get("interval_sec", 60)),
                                instruments=[x.upper() for x in s.get("instruments", ["BTC", "ETH", "SOL"])],
                                ttl_sec=int(s.get("ttl_sec", 120)), timeout_sec=float(s.get("timeout_sec", 20)),
                                params=s.get("params", {}) or {}))
    names = [c.name for c in out]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:   # name bildet signal_id und Intervall-Buchfuehrung, muss also eindeutig sein
        raise ValueError(f"Systemname mehrfach in {path}: {', '.join(dupes)}")
    return out


class Runner:
    def __init__(self, systems: list[tuple[SystemConfig, SignalSystem]], quotes: QuoteReader, cpms: httpx.Client,
                 clock: Callable[[], datetime] = utcnow, post_retries: int = 3, sleep: Callable[[float], None] = time.sleep):
        self.systems = systems
        self.quotes = quotes
        self.cpms = cpms
        self.clock = clock
        self.post_retries = post_retries
        self.sleep = sleep
        self.last_run: dict[str, datetime] = {}
        self.pool = cf.ThreadPoolExecutor(max_workers=max(1, len(systems)))

    def due(self, cfg: SystemConfig, now: datetime) -> bool:
        last = self.last_run.get(cfg.name)
        if last is None:
            return True
        return (now - last).total_seconds() >= cfg.interval_sec - 0.5

    def run_once(self, now: datetime | None = None) -> list[dict]:
        now = now or self.clock()
        minute = floor_minute(now)
        results: list[dict] = []
        for cfg, system in self.systems:
            if not cfg.enabled or not self.due(cfg, now):
                continue
            self.last_run[cfg.name] = now
            ctx = RunContext(minute, self.quotes)
            fut = self.pool.submit(system.evaluate, ctx, cfg.instruments)
            try:
                signals = fut.result(timeout=cfg.timeout_sec)
            except cf.TimeoutError:
                log.error("System %s zu langsam (> %s s), Lauf abgebrochen", cfg.name, cfg.timeout_sec)
                continue
            except Exception:  # noqa: BLE001 - nur dieser Lauf bricht ab
                log.exception("System %s fehlgeschlagen", cfg.name)
                continue
            for s in signals:
                results.append(self.send(cfg, s, minute))
        return results

    def send(self, cfg: SystemConfig, s: Signal, minute: datetime) -> dict:
        body = {"signal_id": signal_id(cfg.name, s.symbol, minute), "signal_ts": iso(minute), "symbol": s.symbol,
                "side": s.side, "strategy": cfg.name, "basket_id": cfg.basket_id, "ttl_sec": cfg.ttl_sec}
        if s.metrics:
            body["metrics"] = s.metrics
        if s.notes:
            body["notes"] = s.notes
        if s.validation:
            body["validation"] = s.validation
        for attempt in range(1, self.post_retries + 1):
            try:
                r = self.cpms.post("/v1/signals", json=body)
                if r.status_code < 500:
                    log.info("Signal %s -> %s %s", body["signal_id"], r.status_code, r.text[:200])
                    return {"signal": body, "status_code": r.status_code, "response": r.json()}
                err = f"{r.status_code}"
            except httpx.HTTPError as e:
                err = str(e)
            log.warning("Senden %s fehlgeschlagen (%s), Versuch %s", body["signal_id"], err, attempt)
            self.sleep(min(2 ** attempt, 10))
        return {"signal": body, "status_code": None, "error": err}

    def run_forever(self) -> None:
        while True:
            now = self.clock()
            self.run_once(now)
            # bis zum Beginn der naechsten Sekunde 5 der Minute schlafen (Kurs der Minute ist dann meist da)
            nxt = 60 - now.second + 5
            self.sleep(nxt if nxt <= 60 else nxt - 60)


def main() -> None:
    setup_logging("csig")
    cfg_path = env("CSIG_CONFIG", "/app/csig.yaml")
    systems = [(c, build_system(c)) for c in load_config(cfg_path)]
    log.info("CSIG startet mit %s", [f"{c.basket_id}/{c.name}" for c, _ in systems if c.enabled])
    quotes = QuoteReader(make_engine(env("QUOTES_DB_URL", required=True), pool_size=2))
    cpms = httpx.Client(base_url=env("CPMS_URL", "http://cpos-api:8098"), timeout=10)
    Runner(systems, quotes, cpms).run_forever()
