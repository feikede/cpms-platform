"""Bewertung des Portfolios: Equity, Exposure, offenes Risiko, Risikozustand."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection

from cpms_common.quotes import QuoteReader
from cpms_common.symbols import QUOTE, to_binance

from . import repo
from .params import RiskParams

ACTIVE = ("ENTRY_PENDING", "OPEN", "EXIT_PENDING", "ERROR")


@dataclass
class Snapshot:
    usdc_total: Decimal
    usdc_free: Decimal
    usdc_in_flight: Decimal
    crypto_value: Decimal
    equity: Decimal
    open_risk: Decimal
    by_symbol: dict[str, dict] = field(default_factory=dict)
    open_positions: int = 0

    @property
    def invested_pct(self) -> Decimal:
        return (self.crypto_value / self.equity * 100) if self.equity > 0 else Decimal(0)


def position_risk(qty: Decimal, entry: Decimal, stop: Decimal, p: RiskParams) -> Decimal:
    """Verlust bis zum Stop in USDC, bezogen auf den Einstand, plus Kostenpuffer. 0, wenn der Stop ueber E liegt."""
    if qty <= 0 or stop >= entry:
        return Decimal(0)
    return qty * (entry - stop) + qty * stop * p.cost_buffer


def snapshot(c: Connection, quotes: QuoteReader, p: RiskParams) -> Snapshot:
    acct = repo.kv_get(c, "account", {}) or {}
    bal = {k: Decimal(v) for k, v in (acct.get("balances") or {}).items()}
    holds = {k: Decimal(v) for k, v in (acct.get("holds") or {}).items()}
    usdc_total = bal.get(QUOTE, Decimal(0))
    usdc_free = usdc_total - holds.get(QUOTE, Decimal(0))
    in_flight = Decimal(c.execute(text(
        "SELECT coalesce(sum(greatest(coalesce(requested_quote,0) - filled_quote, 0)), 0) FROM orders "
        "WHERE NOT finalized AND side='BUY'")).scalar())
    rows = c.execute(text(f"SELECT * FROM positions WHERE state IN {ACTIVE}")).all()
    crypto, risk = Decimal(0), Decimal(0)
    by: dict[str, dict] = {}
    for r in rows:
        q = quotes.latest(to_binance(r.symbol))
        bid = q.bid if q else (Decimal(r.avg_entry_price) if r.avg_entry_price else Decimal(0))
        qty = Decimal(r.qty)
        val = qty * bid
        crypto += val
        if r.stop_price is not None and r.avg_entry_price is not None:
            risk += position_risk(qty, Decimal(r.avg_entry_price), Decimal(r.stop_price), p)
        by[r.symbol] = {"qty": qty, "bid": bid, "value": val, "position": r}
    return Snapshot(usdc_total, usdc_free, in_flight, crypto, usdc_total + crypto, risk, by,
                    sum(1 for r in rows if r.state in ("ENTRY_PENDING", "OPEN", "EXIT_PENDING")))


def peak_and_drawdown(c: Connection, equity: Decimal) -> tuple[Decimal, Decimal]:
    peak = Decimal(repo.kv_get(c, "peak_nav", "0") or "0")
    if equity > peak:
        peak = equity
        repo.kv_set(c, "peak_nav", str(peak))
    dd = (1 - equity / peak) if peak > 0 else Decimal(0)
    return peak, dd


def day_start_nav(c: Connection, now: datetime) -> Decimal | None:
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    v = c.execute(text("SELECT nav FROM nav_snapshots WHERE ts >= :d ORDER BY ts LIMIT 1"), {"d": day}).scalar()
    return Decimal(v) if v is not None else None


def loss_streak(c: Connection, since: datetime | None) -> tuple[int, datetime | None]:
    sql = "SELECT realized_pnl, closed_at FROM positions WHERE state='CLOSED'"
    params: dict = {}
    if since:
        sql += " AND closed_at > :s"
        params["s"] = since
    rows = c.execute(text(sql + " ORDER BY closed_at DESC LIMIT 20"), params).all()
    n = 0
    for r in rows:
        if Decimal(r.realized_pnl) < 0:
            n += 1
        else:
            break
    return n, (rows[0].closed_at if rows else None)


def evaluate_risk_state(c: Connection, now: datetime, snap: Snapshot, p: RiskParams, *, price_ok: bool,
                        cexe_ready: bool) -> tuple[str, str | None]:
    """Bildet die Regeln auf die API-Zustaende ab: ACTIVE, DEGRADED, HALT_ENTRIES, HALT_ALL, PAUSED."""
    halt = repo.kv_get(c, "halt_all")
    if halt:
        return "HALT_ALL", halt
    _peak, dd = peak_and_drawdown(c, snap.equity)
    if dd >= p.dd_kill:
        reason = f"Kill-Switch: Rueckgang {dd * 100:.1f} % vom Equity-Hoch"
        repo.kv_set(c, "halt_all", reason)
        repo.alert(c, "CRITICAL", "KILL_SWITCH", reason, dedupe_key="kill_switch")
        return "HALT_ALL", reason
    if repo.kv_get(c, "paused"):
        return "PAUSED", "manuell pausiert"
    start = day_start_nav(c, now)
    if start and start > 0 and (start - snap.equity) / start >= p.max_daily_loss_pct:
        return "HALT_ENTRIES", "Tagesverlust-Grenze"
    reset = repo.kv_get(c, "streak_reset_at")
    n, last = loss_streak(c, datetime.fromisoformat(reset) if reset else None)
    if n >= p.loss_streak and last and now - last < timedelta(hours=p.loss_streak_pause_h):
        return "HALT_ENTRIES", f"{n} Verluste in Folge"
    if not price_ok:
        return "DEGRADED", "Kurse veraltet"
    if not cexe_ready:
        return "DEGRADED", "CEXE nicht bereit"
    return "ACTIVE", None
