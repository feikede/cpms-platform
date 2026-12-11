"""Markttrend T (aus BTC), Volatilitaet S je Coin und Crash-Notbremse RISK_OFF.

Formeln: docs/risikokonzept.md, Abschnitte "Markttrend T aus BTC", "Volatilitaet S je Coin", "Notbremse".
Eingaben sind Stundenschlusskurse als Liste (Stundenbeginn, Mid), aufsteigend; fehlende Stunden fehlen.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from ..params import RiskParams
from .mathd import ONE, ZERO, clamp, ln, median, sqrt, tanh

Hourly = list[tuple[datetime, Decimal]]

BAR_MINUTES = 1             # CPMS fuehrt Stops auf Minutenkursen: ein Bar = 1 Minute


def sigma_per_bar(S: Decimal, p: RiskParams) -> Decimal:
    """Rechnet S (Bewegung ueber vol_horizon_h Stunden) auf die Standardabweichung je Bar zurueck.

    Wurzel-t-Regel: sigma_bar = S / sqrt(Horizont in Bars). Dimensionslos (Anteil, nicht Prozent).
    """
    return S / sqrt(p.vol_horizon_h * 60 // BAR_MINUTES)


@dataclass(frozen=True)
class VolResult:
    sigma_h: Decimal        # stuendliche Volatilitaet (EWMA)
    sigma_ref: Decimal      # Median der letzten 30 Tage
    sigma_eff: Decimal      # max(sigma, floor * sigma_ref)
    S: Decimal              # sigma_eff * sqrt(12): typische Bewegung ueber 12 h
    sigma_bar: Decimal      # sigma_eff je 1-Minuten-Bar: sigma_eff / sqrt(60) (API-Feld sigma_bar)


def hourly_returns(closes: Hourly) -> list[Decimal]:
    """Log-Renditen aufeinanderfolgender VORHANDENER Stunden; Luecken > 1 h werden uebersprungen."""
    out = []
    for (t0, p0), (t1, p1) in zip(closes, closes[1:]):
        if t1 - t0 == timedelta(hours=1) and p0 > 0 and p1 > 0:
            out.append(ln(p1 / p0))
    return out


def ewma_sigma_series(returns: list[Decimal], halflife_h: int, seed_n: int) -> list[Decimal]:
    """sigma_t^2 = lambda sigma_{t-1}^2 + (1-lambda) r_t^2, Start mit Stichprobenvarianz der ersten seed_n Renditen."""
    if len(returns) < max(2, min(seed_n, len(returns))):
        return []
    lam = Decimal("0.5") ** (ONE / halflife_h)
    seed = returns[: min(seed_n, len(returns))]
    mean = sum(seed, ZERO) / len(seed)
    var = sum(((r - mean) ** 2 for r in seed), ZERO) / max(1, len(seed) - 1)
    series = []
    for r in returns[len(seed):]:
        var = lam * var + (1 - lam) * r * r
        series.append(var.sqrt())
    if not series:
        series.append(var.sqrt())
    return series


def compute_vol(closes: Hourly, p: RiskParams) -> VolResult | None:
    rets = hourly_returns(closes)
    series = ewma_sigma_series(rets, p.vol_halflife_h, p.vol_seed_days * 24)
    if not series:
        return None
    sigma = series[-1]
    ref = median(series[-p.vol_ref_days * 24:]) or sigma
    eff = max(sigma, p.vol_floor_factor * ref)
    return VolResult(sigma, ref, eff, eff * sqrt(p.vol_horizon_h), eff / sqrt(60 // BAR_MINUTES))


def ema(values: list[Decimal], span: int) -> list[Decimal]:
    alpha = Decimal(2) / (span + 1)
    out: list[Decimal] = []
    for v in values:
        out.append(v if not out else alpha * v + (1 - alpha) * out[-1])
    return out


def missing_hours(closes: Hourly, end: datetime, hours: int = 24) -> int:
    end_h = end.replace(minute=0, second=0, microsecond=0)
    have = {t for t, _ in closes if t >= end_h - timedelta(hours=hours)}
    return sum(1 for i in range(1, hours + 1) if end_h - timedelta(hours=i) not in have)


def compute_trend(btc_closes: Hourly, sigma_btc: Decimal, now: datetime, p: RiskParams) -> Decimal | None:
    """T in [-1, +1] oder None (unbekannt -> fail closed: kein Kauf)."""
    if sigma_btc is None or sigma_btc <= 0 or not btc_closes:
        return None
    if missing_hours(btc_closes, now) > p.trend_max_missing_24h:
        return None
    hours = [t for t, _ in btc_closes]
    smooth = dict(zip(hours, ema([c for _, c in btc_closes], p.trend_smoothing_h)))
    t_last = hours[-1]

    def at_or_before(t: datetime) -> Decimal | None:
        best = None
        for h in hours:
            if h <= t:
                best = h
            else:
                break
        return smooth[best] if best is not None and t - best <= timedelta(hours=3) else None

    T = ZERO
    for k, w in zip(p.trend_windows_h, p.trend_weights):
        past = at_or_before(t_last - timedelta(hours=k))
        if past is None:
            return None
        z = ln(smooth[t_last] / past) / (sigma_btc * sqrt(k))
        T += w * tanh(z / p.trend_tanh_scale)
    return clamp(T, -ONE, ONE)


def trend_label(T: Decimal | None) -> str:
    if T is None:
        return "UNKNOWN"
    if T >= Decimal("0.3"):
        return "UP"
    if T <= Decimal("-0.3"):
        return "DOWN"
    return "SIDEWAYS"


def risk_off_triggered(btc_mid_now: Decimal, btc_max_60m: Decimal, btc_max_24h: Decimal, sigma_btc: Decimal,
                       p: RiskParams) -> list[str]:
    """Liefert die zutreffenden Bedingungen (leer = keine)."""
    hits = []
    if btc_max_60m > 0 and btc_mid_now < btc_max_60m * (1 - p.risk_off_1h_sigma * sigma_btc):
        hits.append("BTC_DROP_1H")
    if btc_max_24h > 0 and btc_mid_now < btc_max_24h * (1 - p.risk_off_dd24_sigma * sigma_btc * sqrt(24)):
        hits.append("BTC_BELOW_24H_HIGH")
    return hits
