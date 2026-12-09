"""Quality Gate gegen Bullenfallen (Risikokonzept). Verdaechtige Signale werden nur verworfen.

Intern: Grund BULL_TRAP mit Untergrund. Nach aussen (CPOS-API unveraendert, Rainer 2026-12-08):
THIN_BOOK -> SPREAD_TOO_WIDE, alle anderen -> LOW_CONVICTION. SHORT-Signale laufen nicht durch das Gate.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from ..params import RiskParams
from .mathd import median, sqrt


@dataclass(frozen=True)
class GateInput:
    is_btc: bool
    mid_now: Decimal
    ema24: Decimal | None               # 24-h-EMA der Stundenschlusskurse
    sigma_h: Decimal                    # stuendliche Volatilitaet des Coins
    S: Decimal
    T: Decimal
    high_last_window: Decimal | None    # Hoch der letzten 2 h (Minuten-Mid)
    high_prior: Decimal | None          # Hoch der 22 h davor
    coin_change_60m: Decimal | None     # ln-Rendite 60 min
    btc_change_60m: Decimal | None
    sigma_btc: Decimal | None
    spread_now: Decimal | None          # relativer Spread in Prozent
    spreads_24h: list[Decimal]


@dataclass(frozen=True)
class GateResult:
    sub_reason: str            # OVEREXTENDED | FAILED_BREAKOUT | ISOLATED_SPIKE | THIN_BOOK
    external_reason: str       # SPREAD_TOO_WIDE | LOW_CONVICTION
    detail: str


def external_code(sub: str) -> str:
    return "SPREAD_TOO_WIDE" if sub == "THIN_BOOK" else "LOW_CONVICTION"


def check_bull_trap(g: GateInput, p: RiskParams) -> GateResult | None:
    # 1. Ueberdehnung ueber dem 24-h-EMA
    if g.ema24 and g.sigma_h > 0:
        x = p.trap_overext_x_downtrend if g.T < Decimal("-0.3") else p.trap_overext_x
        limit = g.ema24 * (1 + x * g.sigma_h * sqrt(24))
        if g.mid_now > limit:
            return _r("OVEREXTENDED", f"mid {g.mid_now} > {limit:.8f} (EMA24 {g.ema24:.8f}, x={x})")
    # 2. Gescheiterter Ausbruch: in den letzten 2 h ueber das Hoch der 22 h davor, jetzt > 0,3 S darunter
    if g.high_last_window and g.high_prior and g.high_last_window > g.high_prior:
        if g.mid_now < g.high_prior * (1 - p.trap_breakout_fail_S * g.S):
            return _r("FAILED_BREAKOUT", f"Ausbruch ueber {g.high_prior}, jetzt {g.mid_now}")
    # 3. Anstieg ohne Markt (nicht fuer BTC selbst)
    if not g.is_btc and g.coin_change_60m is not None and g.btc_change_60m is not None and g.sigma_btc:
        if g.coin_change_60m > p.trap_spike_sigma * g.sigma_h and \
                g.btc_change_60m < p.trap_spike_btc_sigma * g.sigma_btc:
            return _r("ISOLATED_SPIKE", f"Coin {g.coin_change_60m:.5f} in 60 min, BTC {g.btc_change_60m:.5f}")
    # 4. Duennes Orderbuch: Spread > 3 x 24-h-Median
    med = median([s for s in g.spreads_24h if s is not None])
    if g.spread_now is not None and med and med > 0 and g.spread_now > p.trap_spread_factor * med:
        return _r("THIN_BOOK", f"Spread {g.spread_now:.5f} % > {p.trap_spread_factor} x Median {med:.5f} %")
    return None


def _r(sub: str, detail: str) -> GateResult:
    return GateResult(sub, external_code(sub), detail)
