"""Stop-Regeln aus dem Risikokonzept, Abschnitt "Anfangsstop und nachgezogener Stop".

- Anfangsstop: Stop0 = E (1 - d_init), d_init = min(8 %, max(1,5 %, k_init m_T S))
- Nachziehen bei jedem Minutenkurs: g = ln(H/E)/S; Stop = max(Stop_alt, H (1 - k(g) m_T S))
- Break-even ab g >= 0,5: Stop >= E (1 + 2 Gebuehr + 0,1 %)
- Gewinnsicherung ab H >= E (1 + 1 %): Stop >= E (1 + 0,5 (H/E - 1)), Art TRAILING
- RISK_OFF: zusaetzlich Stop >= bid (1 - 0,4 S)   (kein Sofortverkauf)
- Der Stop sinkt NIE.
- Nachkauf nur, wenn der neue Break-even mindestens 0,3 % unter dem bid liegt; Stop dann mindestens dort
- Zeitstops: nach 18 h mit g < 0,5, nach 36 h immer (ab letztem Kauf/Nachkauf).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal  # noqa: F401

from ..params import RiskParams
from ..risk.mathd import ZERO, ln
from ..risk.sizing import d_init, m_T


@dataclass(frozen=True)
class StopState:
    entry: Decimal          # E: Einstand je Einheit inkl. Gebuehren
    high: Decimal           # H: hoechster bid seit Eroeffnung
    stop: Decimal
    kind: str               # INITIAL | BREAKEVEN | TRAILING | MANUAL


@dataclass(frozen=True)
class StopUpdate:
    state: StopState
    raised: bool
    old_stop: Decimal
    g: Decimal


def initial_stop(entry: Decimal, S: Decimal, T: Decimal, p: RiskParams) -> Decimal:
    return entry * (1 - d_init(S, T, p))


def breakeven_price(entry: Decimal, p: RiskParams) -> Decimal:
    return entry * (1 + 2 * p.fee_rate + p.breakeven_buffer)


def profit_lock_price(entry: Decimal, high: Decimal, p: RiskParams) -> Decimal | None:
    """Gewinnsicherung in festen Prozent: ab profit_lock_at bleibt der Anteil profit_lock_keep des Hoechstgewinns."""
    if p.profit_lock_at <= 0 or entry <= 0:
        return None
    gain = high / entry - 1
    return entry * (1 + p.profit_lock_keep * gain) if gain >= p.profit_lock_at else None


def gain_in_S(high: Decimal, entry: Decimal, S: Decimal) -> Decimal:
    if entry <= 0 or high <= 0 or S <= 0:
        return ZERO
    return ln(high / entry) / S


def update(st: StopState, bid: Decimal, S: Decimal, T: Decimal, p: RiskParams, *, risk_off: bool = False) -> StopUpdate:
    high = max(st.high, bid)
    g = gain_in_S(high, st.entry, S)
    trail = high * (1 - p.k_of_g(g) * m_T(T, p) * S)
    # Solange der Kurs nie ueber dem Einstand war, ist ein Anheben nur S-Drift: Art bleibt (meist INITIAL),
    # damit ein Ausstieg dort als STOP_LOSS und nicht als TRAILING_STOP gemeldet wird.
    cand, kind = trail, ("TRAILING" if high > st.entry else st.kind)
    if g >= p.breakeven_at_g:
        be = breakeven_price(st.entry, p)
        if be > cand:
            cand, kind = be, "BREAKEVEN"
    lock = profit_lock_price(st.entry, high, p)
    if lock is not None and lock > cand:
        cand, kind = lock, "TRAILING"
    if risk_off:
        ro = bid * (1 - p.risk_off_stop_S * S)
        if ro > cand:
            cand, kind = ro, "TRAILING"
    if cand > st.stop:
        return StopUpdate(StopState(st.entry, high, cand, kind), True, st.stop, g)
    return StopUpdate(StopState(st.entry, high, st.stop, st.kind), False, st.stop, g)


def triggered(bid: Decimal, stop: Decimal) -> bool:
    return bid <= stop


def exit_reason_for(kind: str) -> str:
    return {"INITIAL": "STOP_LOSS", "BREAKEVEN": "BREAKEVEN_STOP"}.get(kind, "TRAILING_STOP")


def time_stop_due(last_entry_at: datetime, now: datetime, g: Decimal, p: RiskParams) -> bool:
    age = now - last_entry_at
    if age >= timedelta(hours=p.time_stop_hard_h):
        return True
    return age >= timedelta(hours=p.time_stop_soft_h) and g < p.breakeven_at_g


def topup_stop(old_stop: Decimal, price: Decimal, S: Decimal, T: Decimal, p: RiskParams) -> Decimal:
    """Beim Nachkauf: Stop_neu = max(Stop_alt, P_Kauf (1 - d_init)). Sinkt nie."""
    return max(old_stop, price * (1 - d_init(S, T, p)))


def topup_entry(qty: Decimal, cost: Decimal, size: Decimal, ask: Decimal, p: RiskParams) -> Decimal:
    """Voraussichtlicher Einstand nach einem Nachkauf ueber `size` USDC zum ask, inkl. Kaufgebuehr."""
    return (cost + size * (1 + p.fee_rate)) / (qty + size / ask)


def topup_allowed(entry_new: Decimal, bid: Decimal, p: RiskParams) -> bool:
    """Passt der Stop auf den neuen Break-even, ohne naeher als topup_min_gap am bid zu liegen?"""
    return not p.topup_require_breakeven or breakeven_price(entry_new, p) <= bid * (1 - p.topup_min_gap)
