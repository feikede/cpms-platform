"""TREND: Trendfolge-Signalsystem (Fachkonzept, Abschnitt "CSIG-System TREND").

Sendet ein LONG-Signal, wenn ein Coin seit mehreren Stunden ruhig und gleichmaessig steigt, noch nicht
ueberdehnt ist und nach einem kleinen Ruecksetzer wieder nach oben dreht. Je Trendphase und Coin hoechstens
ein Signal. Keine SHORT-Signale: den Ausstieg steuert CPMS ueber Stops und Zeitstops (Rainer, 2026-12-18).

Alle Schwellen sind in Vielfachen der stuendlichen Volatilitaet sigma des Coins angegeben (EWMA der
Stundenrenditen wie im Risikokonzept, Untergrenze 0,7 x 30-Tage-Median, S = sigma * sqrt(12)). Gerechnet
wird auf dem Mittelkurs (bid + ask) / 2 der Minutenwerte.

Pruefungen (alle muessen zutreffen):
1. Richtung:     EMA 1 h > EMA 4 h > EMA 12 h, und das seit direction_min_h (alle 30 min geprueft);
                 EMA 4 h hoeher als vor 60 min.
2. Staerke:      z_min <= r6 / (sigma * sqrt(6)) <= z_max und r6 >= r6_min_pct (r6 = Log-Rendite 6 h).
3. Stabilitaet:  R^2 einer Geraden durch ln(Kurs) der letzten 6 h >= r2_min, Effizienz ER (4 h) >= er_min,
                 groesster Ruecksetzer im 6-h-Fenster <= dd_max_x * sigma * sqrt(6).
4. Nicht ueberdehnt (strenger als das Bullenfallen-Gate von CPMS):
                 Abstand zum 24-h-EMA <= overext_x * sigma * sqrt(24),
                 Anstieg in 60 min <= spike_sigma * sigma,
                 Kurs hoechstens breakout_tol_S * S unter dem 2-h-Hoch.
5. Markt:        BTC-6-h-Rendite >= btc_min_z * sigma_BTC * sqrt(6); fuer andere Coins (rel_strength)
                 6-h-Rendite besser als BTC.
6. Daten:        Spread <= spread_factor x 24-h-Median, Kurs nicht veraltet,
                 Luecken im 24-h-Fenster <= max_gap_pct.

Einstieg (entry):
- pullback (Standard): in den letzten 90 min lag der Kurs hoechstens pullback_sigma * sigma ueber dem EMA 1 h,
  und jetzt liegt er ueber dem Hoch der letzten 15 min.
- breakout: Kurs ueber dem Hoch der letzten 6 h.

Sperre: Nach einem Signal sendet TREND fuer den Coin nichts mehr, bis die Trendphase geendet hat
(EMA 1 h < EMA 4 h oder Kurs mehr als trend_end_sigma * sigma * sqrt(4) unter EMA 4 h) und mindestens
lock_min_h Stunden vergangen sind. Der Zustand liegt nur im Speicher; beim Start rechnet TREND die letzten
replay_h Stunden still nach (ohne zu senden) und kennt danach die Sperren wieder.

Kennzahlen sind float (keine Geldbetraege); Kurse kommen als Decimal aus der Kurs-DB.
"""
from __future__ import annotations

import bisect
import logging
import math
from itertools import pairwise
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from statistics import median

from cpms_common.symbols import to_binance

from ..framework import RunContext, Signal

log = logging.getLogger("csig.trend")

BTC = "BTC"
ENTRY_MODES = ("pullback", "breakout")


@dataclass
class TrendParams:
    entry: str = "pullback"
    ema_h: tuple[float, float, float] = (1, 4, 12)
    ema_long_h: float = 24
    direction_min_h: float = 2
    z_min: float = 0.8
    z_max: float = 2.5
    r6_min_pct: float = 0.8
    r2_min: float = 0.6
    er_min: float = 0.3
    er_window_h: float = 4
    dd_max_x: float = 0.6
    overext_x: float = 1.5
    spike_sigma: float = 1.5
    breakout_tol_S: float = 0.15
    btc_min_z: float = -0.5
    rel_strength: bool = True
    spread_factor: float = 2.0
    max_gap_pct: float = 5.0
    max_price_age_sec: int = 120
    pullback_window_min: int = 90
    pullback_sigma: float = 0.25
    resume_window_min: int = 15
    breakout_window_h: float = 6
    lock_min_h: float = 8
    trend_end_sigma: float = 0.5
    replay_h: float = 12
    history_h: float = 72
    vol_halflife_h: int = 24
    vol_floor_factor: float = 0.7
    vol_ref_days: int = 30
    vol_seed_days: int = 7
    vol_min_hours: int = 48

    def __post_init__(self) -> None:
        if self.entry not in ENTRY_MODES:
            raise ValueError(f"entry muss {' oder '.join(ENTRY_MODES)} sein, nicht {self.entry!r}")
        self.ema_h = tuple(float(x) for x in self.ema_h)
        if len(self.ema_h) != 3 or not (self.ema_h[0] < self.ema_h[1] < self.ema_h[2]):
            raise ValueError("ema_h braucht drei aufsteigende Fenster in Stunden, z. B. [1, 4, 12]")
        if self.history_h < self.ema_long_h + self.replay_h + 24:
            raise ValueError("history_h zu klein fuer 24-h-EMA, Nachrechnen und Einschwingen")


# --------------------------------------------------------------------------------------------- Kennzahlen

def sigma_eff(closes: list[tuple[datetime, Decimal]], p: TrendParams) -> float | None:
    """Stuendliche Volatilitaet wie im Risikokonzept: EWMA der Log-Stundenrenditen, Untergrenze aus Median."""
    rets = [math.log(float(b) / float(a)) for (t0, a), (t1, b) in pairwise(closes)
            if t1 - t0 == timedelta(hours=1) and a > 0 and b > 0]
    if len(rets) < p.vol_min_hours:
        return None
    lam = 0.5 ** (1 / p.vol_halflife_h)
    seed = rets[: min(p.vol_seed_days * 24, len(rets))]
    mean = sum(seed) / len(seed)
    var = sum((r - mean) ** 2 for r in seed) / max(1, len(seed) - 1)
    series = []
    for r in rets[len(seed):]:
        var = lam * var + (1 - lam) * r * r
        series.append(math.sqrt(var))
    if not series:
        series.append(math.sqrt(var))
    ref = median(series[-p.vol_ref_days * 24:])
    return max(series[-1], p.vol_floor_factor * ref)


def r_squared(ys: list[float]) -> float:
    """Bestimmtheitsmass einer Geraden durch gleichabstaendige Punkte ys."""
    n = len(ys)
    if n < 3:
        return 0.0
    mx = (n - 1) / 2
    my = sum(ys) / n
    sxx = sum((i - mx) ** 2 for i in range(n))
    sxy = sum((i - mx) * (y - my) for i, y in enumerate(ys))
    syy = sum((y - my) ** 2 for y in ys)
    if syy == 0 or sxx == 0:
        return 0.0
    return (sxy * sxy) / (sxx * syy)


def efficiency_ratio(xs: list[float]) -> float:
    """Kaufman: Nettobewegung / Summe der Einzelbewegungen (0 = Zickzack, 1 = Gerade)."""
    if len(xs) < 2:
        return 0.0
    path = sum(abs(b - a) for a, b in pairwise(xs))
    return abs(xs[-1] - xs[0]) / path if path > 0 else 0.0


def max_drawdown(xs: list[float]) -> float:
    """Groesster Rueckgang vom bisherigen Hoch, als Log-Differenz (positiv)."""
    peak = -math.inf
    dd = 0.0
    for x in xs:
        peak = max(peak, x)
        dd = max(dd, math.log(peak / x))
    return dd


# --------------------------------------------------------------------------------------------- Kursreihe

class Series:
    """Minutenreihe eines Coins mit fortgeschriebenen EMAs (Fenster in Minuten)."""

    def __init__(self, spans_min: list[float]):
        self.t: list[datetime] = []
        self.mid: list[float] = []
        self.spread: list[float | None] = []
        self.fetched: list[datetime] = []
        self.alphas = [2 / (s + 1) for s in spans_min]
        self.ema: list[list[float]] = [[] for _ in spans_min]

    def append(self, t: datetime, mid: float, spread: float | None, fetched: datetime | None) -> None:
        if (self.t and t <= self.t[-1]) or mid <= 0:
            return
        self.t.append(t)
        self.mid.append(mid)
        self.spread.append(spread)
        self.fetched.append(fetched or t)
        for a, e in zip(self.alphas, self.ema, strict=True):
            e.append(mid if not e else a * mid + (1 - a) * e[-1])

    def trim(self, before: datetime) -> None:
        k = bisect.bisect_left(self.t, before)
        if k > 0:
            for lst in (self.t, self.mid, self.spread, self.fetched, *self.ema):
                del lst[:k]

    def idx_at(self, t: datetime) -> int:
        """Index des letzten Werts mit Zeit <= t, -1 wenn keiner."""
        return bisect.bisect_right(self.t, t) - 1

    def idx_after(self, t: datetime) -> int:
        """Index des ersten Werts mit Zeit > t."""
        return bisect.bisect_right(self.t, t)


@dataclass
class Check:
    trend_ok: bool
    trigger: bool
    not_overextended: bool
    ended: bool
    metrics: dict = field(default_factory=dict)
    failed: str = ""

    @property
    def signal(self) -> bool:
        return self.trend_ok and self.trigger and self.not_overextended


@dataclass
class Lock:
    at: datetime
    ended: bool = False


# --------------------------------------------------------------------------------------------- System

class TrendSystem:
    def __init__(self, name: str = "TREND", **params):
        self.name = name
        self.p = TrendParams(**params)
        e1, e4, e12 = self.p.ema_h
        self._spans = [e1 * 60, e4 * 60, e12 * 60, self.p.ema_long_h * 60]
        self.series: dict[str, Series] = {}
        self.locks: dict[str, Lock] = {}
        self.last_step: dict[str, datetime] = {}
        self._sigma: dict[tuple[str, datetime], float | None] = {}

    # ---- Daten

    def _load(self, ctx: RunContext, sym: str) -> Series:
        now = ctx.run_ts
        ser = self.series.get(sym)
        if ser is None:
            ser = self.series[sym] = Series(self._spans)
        start = ser.t[-1] if ser.t else now - timedelta(hours=self.p.history_h)
        for q in ctx.quotes.minutes(to_binance(sym), start, now):
            spread = float(q.spread_pct) if q.source == "ticker" else None
            ser.append(q.minute, float(q.mid), spread, q.fetched_at)
        ser.trim(now - timedelta(hours=self.p.history_h))
        return ser

    def _sigma_at(self, ctx: RunContext, sym: str, t: datetime) -> float | None:
        hour = t.replace(minute=0, second=0, microsecond=0)
        key = (sym, hour)
        if key not in self._sigma:
            hours = (self.p.vol_ref_days + self.p.vol_seed_days) * 24 + 1
            self._sigma[key] = sigma_eff(ctx.quotes.hourly_closes(to_binance(sym), hour, hours), self.p)
            keep = hour - timedelta(hours=self.p.replay_h + 2)
            for k in [k for k in self._sigma if k[1] < keep]:
                del self._sigma[k]
        return self._sigma[key]

    # ---- Bewertung eines Zeitpunkts (nur Daten bis einschliesslich Index i)

    def check(self, ctx: RunContext, sym: str, i: int) -> Check | None:
        p = self.p
        ser = self.series[sym]
        t = ser.t[i]
        price = ser.mid[i]
        H = timedelta(hours=1)

        if ser.t[0] > t - timedelta(hours=p.ema_long_h):
            return None                                            # zu wenig Historie
        n24 = i - ser.idx_at(t - 24 * H)
        if n24 < (1 - p.max_gap_pct / 100) * 24 * 60:
            return None                                            # zu viele Luecken
        sigma = self._sigma_at(ctx, sym, t)
        if not sigma:
            return None
        i6 = ser.idx_at(t - 6 * H)
        if i6 < 0 or t - ser.t[i6] > 6 * H + timedelta(minutes=5):
            return None

        e1, e4, _e12, e24 = (e[i] for e in ser.ema)
        ended = e1 < e4 or price < e4 * math.exp(-p.trend_end_sigma * sigma * 2)

        # 1. Richtung
        i60 = ser.idx_at(t - H)
        e4_60 = ser.ema[1][i60]
        probes = {ser.idx_at(t - timedelta(minutes=30 * n)) for n in range(int(p.direction_min_h * 2) + 1)}
        direction = e4 > e4_60 and all(ser.ema[0][k] > ser.ema[1][k] > ser.ema[2][k] for k in probes)
        # 2. Staerke
        r6 = math.log(price / ser.mid[i6])
        z6 = r6 / (sigma * math.sqrt(6))
        strength = p.z_min <= z6 <= p.z_max and r6 >= p.r6_min_pct / 100
        # 3. Stabilitaet (5-Minuten-Raster)
        win6 = ser.mid[i6:i + 1]
        logs6 = [math.log(x) for x in win6[::5]] + ([math.log(price)] if (len(win6) - 1) % 5 else [])
        r2 = r_squared(logs6)
        i4 = ser.idx_at(t - p.er_window_h * H)
        er = efficiency_ratio(ser.mid[i4:i + 1:5] + ([price] if (i - i4) % 5 else []))
        dd = max_drawdown(win6)
        stable = r2 >= p.r2_min and er >= p.er_min and dd <= p.dd_max_x * sigma * math.sqrt(6)
        # 4. Nicht ueberdehnt
        dist24 = math.log(price / e24)
        r60 = math.log(price / ser.mid[i60])
        high2h = max(ser.mid[ser.idx_at(t - 2 * H):i + 1])
        S = sigma * math.sqrt(12)
        not_over = (dist24 <= p.overext_x * sigma * math.sqrt(24) and r60 <= p.spike_sigma * sigma
                    and price >= high2h * (1 - p.breakout_tol_S * S))
        # 5. Markt
        market, btc_r6 = self._market_ok(ctx, sym, t, r6)
        # 6. Spread
        spread_ok = True
        if ser.spread[i] is not None:
            sp = [s for s in ser.spread[ser.idx_after(t - 24 * H):i:5] if s is not None]
            med = median(sp) if sp else None
            spread_ok = not med or ser.spread[i] <= p.spread_factor * med

        # Einstieg
        if p.entry == "pullback":
            lo = ser.idx_after(t - timedelta(minutes=p.pullback_window_min))
            band = 1 + p.pullback_sigma * sigma
            touched = any(ser.mid[k] <= ser.ema[0][k] * band for k in range(lo, i))
            recent = ser.mid[ser.idx_after(t - timedelta(minutes=p.resume_window_min)):i]
            trigger = touched and bool(recent) and price > max(recent)
        else:
            prior = ser.mid[ser.idx_after(t - p.breakout_window_h * H):i]
            trigger = bool(prior) and price > max(prior)

        checks = {"direction": direction, "strength": strength, "stability": stable, "market": market,
                  "spread": spread_ok}
        failed = ",".join(k for k, v in checks.items() if not v)
        metrics = {"z6": round(z6, 4), "r6_pct": round(r6 * 100, 4), "r2": round(r2, 4), "er": round(er, 4),
                   "dd_sigma": round(dd / sigma, 4),
                   "dist_ema24_sigma": round(dist24 / (sigma * math.sqrt(24)), 4),
                   "r60_sigma": round(r60 / sigma, 4), "sigma_h": round(sigma, 6)}
        if btc_r6 is not None:
            metrics["btc_r6_pct"] = round(btc_r6 * 100, 4)
        return Check(trend_ok=not failed, trigger=trigger, not_overextended=not_over, ended=ended,
                     metrics=metrics, failed=failed)

    def _market_ok(self, ctx: RunContext, sym: str, t: datetime, r6: float) -> tuple[bool, float | None]:
        btc = self.series.get(BTC)
        if btc is None:
            return False, None
        j = btc.idx_at(t)
        j6 = btc.idx_at(t - timedelta(hours=6))
        if j < 0 or j6 < 0 or t - btc.t[j] > timedelta(minutes=5):
            return False, None
        sigma_btc = self._sigma_at(ctx, BTC, t)
        if not sigma_btc:
            return False, None
        btc_r6 = math.log(btc.mid[j] / btc.mid[j6])
        ok = btc_r6 >= self.p.btc_min_z * sigma_btc * math.sqrt(6)
        if ok and sym != BTC and self.p.rel_strength:
            ok = r6 > btc_r6
        return ok, btc_r6

    # ---- Zustand je Coin

    def step(self, ctx: RunContext, sym: str, i: int) -> Check | None:
        """Bewertet Index i und fuehrt die Sperre fort. Liefert den Check, wenn ein Signal faellig ist."""
        ser = self.series[sym]
        t = ser.t[i]
        self.last_step[sym] = t
        res = self.check(ctx, sym, i)
        lock = self.locks.get(sym)
        if lock is not None:
            if res is not None and res.ended:
                lock.ended = True
            if lock.ended and t - lock.at >= timedelta(hours=self.p.lock_min_h):
                del self.locks[sym]
            return None
        if res is not None and res.signal:
            self.locks[sym] = Lock(t)
            return res
        return None

    def evaluate(self, ctx: RunContext, instruments: list[str]) -> list[Signal]:
        now = ctx.run_ts
        for sym in dict.fromkeys([*instruments, BTC]):
            self._load(ctx, sym)
        fresh_after = now - timedelta(seconds=self.p.max_price_age_sec + 60)
        out: list[Signal] = []
        for sym in instruments:
            ser = self.series[sym]
            if not ser.t:
                continue
            first_run = sym not in self.last_step
            since = self.last_step.get(sym, now - timedelta(hours=self.p.replay_h))
            for k in range(ser.idx_after(since), len(ser.t)):
                res = self.step(ctx, sym, k)
                if res is None:
                    continue
                # Beim ersten Lauf wird nur nachgerechnet; sonst senden, wenn der Kurs noch frisch ist.
                if first_run and k < len(ser.t) - 1:
                    log.info("%s: %s Signal bei %s beim Nachrechnen erkannt, gesperrt",
                             self.name, sym, ser.t[k])
                    continue
                if ser.t[k] < fresh_after:
                    log.info("%s: %s Signal bei %s verworfen, Kurs veraltet", self.name, sym, ser.t[k])
                    continue
                out.append(Signal(symbol=sym, side="LONG", metrics=res.metrics,
                                  notes=f"TREND {self.p.entry}"))
        return out
