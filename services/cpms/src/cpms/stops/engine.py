"""Stop-Regeln aus dem Risikokonzept, Abschnitt "Anfangsstop und nachgezogener Stop".

- Anfangsstop: Stop0 = E (1 - d_init), d_init = min(8 %, max(1,5 %, k_init m_T S))
- Nachziehen bei jedem Minutenkurs: g = ln(H/E)/S; Stop = max(Stop_alt, H (1 - k(g) m_T S))
- Break-even ab g >= 0,5: Stop >= E (1 + 2 Gebuehr + 0,1 %)
- RISK_OFF: zusaetzlich Stop >= bid (1 - 0,4 S)   (kein Sofortverkauf)
- Der Stop sinkt NIE.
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
