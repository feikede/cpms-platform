"""Risiko- und Stop-Parameter mit Startwerten aus dem Risikokonzept (docs/risikokonzept.md).

Alle Zahlen sind Startwerte fuer Backtests, keine geprueften Optima. Die Rekalibrierung (alle 48 h)
schreibt neue Versionen in die Tabelle risk_params; CPMS laedt die juengste gueltige Version beim
naechsten Signal. Offene Positionen behalten die Version, mit der sie eroeffnet wurden (params_version).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields, replace
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection

D = Decimal


@dataclass(frozen=True)
class RiskParams:
    version: int = 1                           # von Rainer gepflegt: bei jeder Aenderung der Codewerte erhoehen
    # Trend T aus BTC
    trend_windows_h: tuple[int, int, int] = (12, 48, 168)
    trend_weights: tuple[Decimal, Decimal, Decimal] = (D("0.45"), D("0.35"), D("0.20"))
    trend_smoothing_h: int = 3
    trend_tanh_scale: Decimal = D("2")
    trend_max_missing_24h: int = 2
    trend_block: Decimal = D("-0.6")            # T <= -0.6: keine neuen Positionen (Rainer)
    # Volatilitaet S
    vol_halflife_h: int = 24
    vol_floor_factor: Decimal = D("0.7")
    vol_horizon_h: int = 12
    vol_ref_days: int = 30
    vol_seed_days: int = 7
    # Groesse
    r_base: Decimal = D("0.005")               # 0,5 % der Equity je Trade
    cost_buffer: Decimal = D("0.003")          # c
    max_position_pct: Decimal = D("0.30")      # Bestand je Coin max. 30 % der Equity (Rainer)
    max_order_usdc: Decimal = D("5000")        # nur technische Obergrenze
    min_order_usdc: Decimal = D("10")
    dust_limit_usdc: Decimal = D("10")         # max(Boersenminimum, 10 USDC)
    usdc_reserve: Decimal = D("50")
    downgrade_size_factor: Decimal = D("0.5")
    buy_slippage_pct: Decimal = D("0.003")     # LIMIT_IOC-Limit = ask * (1 + x)
    # Stops
    k_init: Decimal = D("1.2")
    d_min: Decimal = D("0.015")
    d_max: Decimal = D("0.08")
    k_steps: tuple[tuple[Decimal, Decimal], ...] = ((D("0.5"), D("1.2")), (D("1.0"), D("1.0")),
                                                  (D("1.5"), D("0.7")), (D("Infinity"), D("0.5")))
    k_scale: Decimal = D("1.0")
    trend_stop_mult: Decimal = D("0.2")        # m_T = 1 + 0,2 T
    breakeven_at_g: Decimal = D("0.5")
    breakeven_buffer: Decimal = D("0.001")
    profit_lock_at: Decimal = D("0.01")        # Gewinnsicherung ab H/E - 1 >= 1 % (Rainer); 0 = aus
    profit_lock_keep: Decimal = D("0.5")       # Anteil des Hoechstgewinns, den der Stop mindestens haelt
    topup_require_breakeven: bool = True       # Nachkauf nur, wenn der Stop auf den neuen Break-even passt (Rainer)
    topup_min_gap: Decimal = D("0.003")        # Mindestabstand bid -> neuer Break-even-Stop beim Nachkauf
    fee_rate: Decimal = D("0.00075")           # je Seite, Zahlung in BNB
    time_stop_soft_h: int = 18
    time_stop_hard_h: int = 36
    # RISK_OFF (Crash-Notbremse: nur Stops eng ziehen, kein Sofortverkauf - Rainer)
    risk_off_1h_sigma: Decimal = D("3")
    risk_off_dd24_sigma: Decimal = D("2.5")
    risk_off_min_h: int = 6
    risk_off_stop_S: Decimal = D("0.4")
    # Portfolio
    max_open_risk_pct: Decimal = D("0.02")
    total_exposure_base: Decimal = D("0.60")
    total_exposure_trend: Decimal = D("0.30")
    total_exposure_min: Decimal = D("0.30")
    total_exposure_max: Decimal = D("0.80")
    max_daily_loss_pct: Decimal = D("0.03")
    loss_streak: int = 4
    loss_streak_pause_h: int = 12
    dd_reduce: Decimal = D("0.08")
    dd_kill: Decimal = D("0.15")
    # Signalannahme
    max_signal_age_s: int = 60
    cooldown_min: int = 30
    max_open_positions: int = 5
    max_price_age_s: int = 120
    max_spread_pct: Decimal = D("0.5")        # Plausibilitaet: Spread in Prozent
    # Bullenfallen-Gate
    trap_overext_x: Decimal = D("2.0")
    trap_overext_x_downtrend: Decimal = D("1.5")
    trap_breakout_window_h: int = 2
    trap_breakout_fail_S: Decimal = D("0.3")
    trap_spike_sigma: Decimal = D("2.5")
    trap_spike_btc_sigma: Decimal = D("1.0")   # Annahme: "BTC nicht" = BTC < 1 sigma im selben Zeitraum
    trap_spread_factor: Decimal = D("3")
    # BNB
    min_bnb_usdc: Decimal = D("10")

    def to_json(self) -> str:
        d = asdict(self)
        return json.dumps(d, default=str)

    def k_of_g(self, g: Decimal) -> Decimal:
        for upper, k in self.k_steps:
            if g < upper:
                return k * self.k_scale
        return self.k_steps[-1][1] * self.k_scale


def _coerce(name: str, value, default):
    if isinstance(default, Decimal):
        return Decimal(str(value))
    if isinstance(default, int) and not isinstance(default, bool):
        return int(value)
    if isinstance(default, tuple):
        if name == "k_steps":
            return tuple((Decimal(str(a)), Decimal(str(b))) for a, b in value)
        if name == "trend_weights":
            return tuple(Decimal(str(x)) for x in value)
        return tuple(int(x) for x in value)
    return value


def from_dict(data: dict, base: RiskParams | None = None) -> RiskParams:
    base = base or RiskParams()
    kw = {}
    names = {f.name: getattr(base, f.name) for f in fields(base)}
    for k, v in data.items():
        if k in names and k != "version":
            kw[k] = _coerce(k, v, names[k])
    return replace(base, **kw)


def load_params(conn: Connection, version: int | None = None) -> RiskParams:
    """Juengste gueltige Version (oder eine bestimmte) aus risk_params, sonst Codewerte (RiskParams.version)."""
    if version is not None and version > 0:
        row = conn.execute(text("SELECT version, params FROM risk_params WHERE version=:v"), {"v": version}).first()
    else:
        row = conn.execute(text("SELECT version, params FROM risk_params WHERE valid_from <= now() "
                                "ORDER BY version DESC LIMIT 1")).first()
    if row is None:
        return RiskParams()
    return replace(from_dict(row.params), version=row.version)


__all__ = ["RiskParams", "load_params", "from_dict", "field"]
