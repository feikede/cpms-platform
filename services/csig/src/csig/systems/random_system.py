"""RANDOM: sendet je Lauf und Instrument mit Wahrscheinlichkeit p ein LONG-Signal (Standard p = 2/1440,
also im Mittel zwei Signale je Instrument und Tag bei Minutentakt). Keine Verkaufssignale - Positionen
enden ueber die Stops. Bei veraltetem Kurs kein Signal. Startwert des Zufallsgenerators einstellbar."""
from __future__ import annotations

import random

from cpms_common.symbols import to_binance

from ..framework import RunContext, Signal


class RandomSystem:
    def __init__(self, name: str = "RANDOM", p: float = 2 / 1440, seed: int | None = None, max_price_age_sec: int = 120):
        self.name = name
        self.p = float(p)
        self.rng = random.Random(seed)
        self.max_price_age_sec = max_price_age_sec

    def evaluate(self, ctx: RunContext, instruments: list[str]) -> list[Signal]:
        out = []
        for sym in instruments:
            draw = self.rng.random()          # immer ziehen, damit die Folge reproduzierbar bleibt
            q = ctx.quotes.latest(to_binance(sym))
            if q is None:
                continue
            ref = q.fetched_at or q.minute
            if (ctx.run_ts - ref).total_seconds() > self.max_price_age_sec + 60:
                continue
            if draw < self.p:
                out.append(Signal(symbol=sym, side="LONG", metrics={"p": self.p}, notes="RANDOM"))
        return out
