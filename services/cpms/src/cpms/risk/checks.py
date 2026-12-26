"""Pruefreihenfolge fuer LONG-Signale (Fachkonzept "Risikopruefung" + Risikokonzept).

Die erste fehlschlagende Pruefung bestimmt den Ablehnungsgrund (abschliessende ReasonCode-Liste der CPOS-API).
Interne Gruende (BULL_TRAP + Untergrund, ASSET_LIMIT) werden zusaetzlich gespeichert, nie nach aussen gegeben.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from cpms_common.symbols import NEVER_TRADE

from ..params import RiskParams
from ..stops.engine import topup_allowed, topup_entry
from .gate import GateInput, check_bull_trap
from .sizing import SizeInput, SizeResult, order_size


@dataclass
class SignalView:
    signal_id: str
    symbol: str              # Base-Asset, z. B. ETH
    side: str
    signal_ts: datetime
    received_at: datetime
    ttl_sec: int | None = None
    validation: str | None = None
    size_hint: Decimal | None = None


@dataclass
class LongContext:
    now: datetime
    allowed_symbols: set[str]
    risk_state: str                  # ACTIVE | DEGRADED | HALT_ENTRIES | HALT_ALL | PAUSED
    cexe_ready: bool
    reconcile_ok: bool
    product_locked: bool
    busy: bool                       # offene/ungeklaerte Order fuer dieses Produkt
    last_buy_at: datetime | None
    open_positions: int
    has_position: bool
    bid: Decimal | None
    ask: Decimal | None
    quote_age_s: float | None
    T: Decimal | None
    S: Decimal | None
    risk_off: bool
    size: SizeInput | None
    gate: GateInput | None
    pos_qty: Decimal | None = None      # nur Nachkauf: Menge und Kosten der offenen Position
    pos_cost: Decimal | None = None


@dataclass
class Decision:
    status: str                       # ACCEPTED | REJECTED | NOOP
    reason_code: str | None = None
    internal_reason: str | None = None
    internal_detail: str | None = None
    size: SizeResult | None = None
    notes: list[str] = field(default_factory=list)


def reject(code: str, internal: str | None = None, detail: str | None = None) -> Decision:
    return Decision("REJECTED", code, internal, detail)


def evaluate_long(sig: SignalView, c: LongContext, p: RiskParams) -> Decision:
    # VETO aus der Signalquelle
    if sig.validation == "VETO":
        return reject("VETOED")
    # 1. System handelsbereit
    if c.risk_state in ("HALT_ALL", "HALT_ENTRIES", "PAUSED"):
        return reject("RISK_HALT", c.risk_state)
    if not c.cexe_ready:
        return reject("EXEC_ERROR", "CEXE_NOT_READY")
    if not c.reconcile_ok:
        return reject("RISK_HALT", "RECONCILE_FAILED")
    # 2. Signalalter
    max_age = min(p.max_signal_age_s, sig.ttl_sec) if sig.ttl_sec else p.max_signal_age_s
    if (c.now - sig.signal_ts).total_seconds() > max_age:
        return reject("STALE_SIGNAL")
    # 3. Produkt freigegeben (BNB nie)
    if sig.symbol in NEVER_TRADE or sig.symbol not in c.allowed_symbols:
        return reject("UNKNOWN_SYMBOL")
    if c.product_locked:
        return reject("TRADING_DISABLED", "PRODUCT_LOCKED")
    # 4. keine offene oder ungeklaerte Order
    if c.busy:
        return reject("POSITION_BUSY")
    # 5. Abkuehlzeit
    if c.last_buy_at and c.now - c.last_buy_at < timedelta(minutes=p.cooldown_min):
        return reject("COOLDOWN")
    # 6. Anzahl Positionen (nur fuer neue Position)
    if not c.has_position and c.open_positions >= p.max_open_positions:
        return reject("MAX_POSITIONS")
    # Kurs: vorhanden, frisch, plausibel (fail closed)
    if c.bid is None or c.ask is None or c.quote_age_s is None:
        return reject("PRICE_STALE")
    if c.quote_age_s > p.max_price_age_s:
        return reject("PRICE_STALE")
    if not (c.bid > 0 and c.ask >= c.bid):
        return reject("PRICE_STALE", "IMPLAUSIBLE")
    spread_pct = (c.ask - c.bid) / ((c.ask + c.bid) / 2) * 100
    if spread_pct > p.max_spread_pct:
        return reject("SPREAD_TOO_WIDE")
    # Trend und Notbremse
    if c.T is None or c.S is None:
        return reject("BTC_TREND_GATE_UNAVAILABLE")
    if c.T <= p.trend_block:
        return reject("BTC_TREND_GATE_VETO")
    if c.risk_off:
        return reject("RISK_HALT", "RISK_OFF")
    # Bullenfallen-Gate (vor der Groessenberechnung)
    if c.gate is not None:
        trap = check_bull_trap(c.gate, p)
        if trap is not None:
            return reject(trap.external_reason, f"BULL_TRAP:{trap.sub_reason}", trap.detail)
    # Groesse und Grenzen
    if c.size is None:
        return reject("BELOW_MIN_ORDER", "NO_SIZE_INPUT")
    sz = order_size(c.size, p)
    if sz.reason:
        return Decision("REJECTED", sz.reason, sz.internal, f"binding={sz.binding} raw={sz.raw_size:.2f}", sz)
    # Nachkauf nur, wenn der Stop danach auf den neuen Break-even passt
    if c.pos_qty and c.pos_cost is not None:
        entry_new = topup_entry(c.pos_qty, c.pos_cost, sz.size, c.ask, p)
        if not topup_allowed(entry_new, c.bid, p):
            return Decision("REJECTED", "RISK_BUDGET", "TOPUP_BREAKEVEN",
                            f"neuer Einstand {entry_new:.8f}, Break-even zu nah am bid {c.bid}", sz)
    return Decision("ACCEPTED", size=sz)
