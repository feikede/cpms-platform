"""Positionsgroesse: Risikobudget x Trendfaktor / Stopabstand, danach Grenzen (Minimum gewinnt)."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from ..params import RiskParams
from .mathd import ZERO, clamp


def f_T(T: Decimal, p: RiskParams) -> Decimal:
    if T <= p.trend_block:
        return ZERO
    return clamp(Decimal("0.6") + Decimal("0.6") * T, Decimal("0.25"), Decimal("1"))


def m_T(T: Decimal, p: RiskParams) -> Decimal:
    return 1 + p.trend_stop_mult * T


def d_init(S: Decimal, T: Decimal, p: RiskParams) -> Decimal:
    return min(p.d_max, max(p.d_min, p.k_init * m_T(T, p) * S))


def total_exposure_cap(T: Decimal, p: RiskParams) -> Decimal:
    return clamp(p.total_exposure_base + p.total_exposure_trend * T, p.total_exposure_min, p.total_exposure_max)


@dataclass(frozen=True)
class SizeInput:
    equity: Decimal
    T: Decimal
    S: Decimal
    usdc_free: Decimal              # freies USDC (Boersenbestand - holds)
    usdc_in_flight: Decimal         # in laufenden Kauforders gebunden
    asset_value: Decimal            # aktueller Bestand des Coins in USDC (bid)
    total_exposure: Decimal         # Summe aller Positionen in USDC
    open_risk: Decimal              # offenes Verlustrisiko aller Positionen
    drawdown: Decimal = ZERO        # Rueckgang vom Equity-Hoch (positiv, z. B. 0.05)
    size_hint: Decimal | None = None
    downgrade: bool = False
    stop_distance: Decimal | None = None   # fuer Nachkauf: tatsaechlicher Abstand zum neuen Stop
    asset_risk: Decimal = ZERO      # Nachkauf: Verlustrisiko des vorhandenen Bestands bis zum Stop (USDC)


@dataclass(frozen=True)
class SizeResult:
    size: Decimal
    reason: str | None              # externer ReasonCode bei Ablehnung
    internal: str | None            # z. B. ASSET_LIMIT
    raw_size: Decimal
    binding: str                    # welche Grenze gegriffen hat
    d: Decimal


def order_size(x: SizeInput, p: RiskParams) -> SizeResult:
    fT = f_T(x.T, p)
    d = x.stop_distance if x.stop_distance is not None else d_init(x.S, x.T, p)
    r_base = p.r_base / 2 if x.drawdown >= p.dd_reduce else p.r_base
    budget = r_base * x.equity * fT     # Risikobudget je Asset (Rainer: Nachkauf nur bis zum max. Risiko je Asset)
    G = budget / (d + p.cost_buffer)
    if x.downgrade:
        G *= p.downgrade_size_factor
    raw = G
    limits = {
        "ASSET_LIMIT": p.max_position_pct * x.equity - x.asset_value,
        # Erstkauf und Nachkaeufe teilen sich ein Budget: vorhandenes Risiko wird abgezogen
        "ASSET_RISK": (budget - x.asset_risk) / (d + p.cost_buffer) if x.asset_risk > 0 else None,
        "SIZE_HINT": x.size_hint if x.size_hint is not None else None,
        "TOTAL_EXPOSURE": total_exposure_cap(x.T, p) * x.equity - x.total_exposure,
        "OPEN_RISK": (p.max_open_risk_pct * x.equity - x.open_risk) / (d + p.cost_buffer),
        "USDC": x.usdc_free - p.usdc_reserve - x.usdc_in_flight,
        "MAX_ORDER": p.max_order_usdc,
    }
    binding = "RISK_BUDGET"
    for name, lim in limits.items():
        if lim is not None and lim < G:
            G, binding = lim, name
    min_size = max(p.dust_limit_usdc, p.min_order_usdc)
    if G >= min_size:
        return SizeResult(G.quantize(Decimal("0.01")), None, None, raw, binding, d)
    reason = {"ASSET_LIMIT": "WEIGHT_CAP", "TOTAL_EXPOSURE": "WEIGHT_CAP", "OPEN_RISK": "RISK_BUDGET",
              "ASSET_RISK": "RISK_BUDGET", "USDC": "INSUFFICIENT_USDC"}.get(binding, "BELOW_MIN_ORDER")
    internal = binding if binding in ("ASSET_LIMIT", "ASSET_RISK") else None
    return SizeResult(max(G, ZERO), reason, internal, raw, binding, d)
