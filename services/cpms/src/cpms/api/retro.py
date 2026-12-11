"""GET /v1/trades/retro - gebuendelter Export abgeschlossener Trades (schema_version cpos.trade-retro.v1)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import text

from cpms_common.decimals import fmt
from cpms_common.symbols import base_of
from cpms_common.timeutil import iso


def trades_retro(c, now: datetime, start_date: str | None, end_date: str | None, days: int, tz: str,
                 symbol: str | None, include_events: bool) -> dict:
    zone = ZoneInfo(tz)
    end_d = date.fromisoformat(end_date) if end_date else now.astimezone(zone).date()
    start_d = date.fromisoformat(start_date) if start_date else end_d - timedelta(days=days - 1)
    if start_d > end_d:
        raise ValueError("start_date nach end_date")
    a = datetime.combine(start_d, datetime.min.time(), zone)
    b = datetime.combine(end_d + timedelta(days=1), datetime.min.time(), zone)
    sql = "SELECT * FROM positions WHERE state='CLOSED' AND closed_at >= :a AND closed_at < :b"
    p: dict = {"a": a, "b": b}
    if symbol:
        sql += " AND symbol=:s"
        p["s"] = base_of(symbol)
    trades, wins, pnl_sum = [], 0, Decimal(0)
    for r in c.execute(text(sql + " ORDER BY closed_at"), p).all():
        orders = [dict(o._mapping) for o in c.execute(text("SELECT * FROM orders WHERE position_id=:p ORDER BY id"),
                                                       {"p": r.id})]
        cost = sum((Decimal(o["filled_quote"]) for o in orders if o["side"] == "BUY"), Decimal(0))
        pnl = Decimal(r.realized_pnl)
        pnl_sum += pnl
        wins += pnl > 0
        sig = c.execute(text("SELECT payload FROM signals WHERE signal_id=:s"), {"s": r.entry_signal_id}).scalar()
        actions = [dict(s._mapping) for s in c.execute(text(
            "SELECT signal_id, side, status, reason_code, received_at FROM signals WHERE position_id=:p ORDER BY id"),
            {"p": r.id})]
        warnings = []
        if cost == 0:
            warnings.append("Kein Kaufwert gefunden")
        t = {"position_id": r.id, "symbol": r.symbol, "close_sell_at": iso(r.closed_at),
             "entry_features": {"sigma_bar": fmt(r.sigma_bar), "params_version": r.params_version,
                                "initial_stop_price": fmt(r.initial_stop_price)},
             "entry_signal": sig,
             "performance": {"net_pnl": fmt(pnl), "return_pct": fmt(pnl / cost * 100) if cost else None,
                             "net_r_multiple": fmt(pnl / Decimal(r.r_usdc)) if r.r_usdc else None,
                             "holding_minutes": (r.closed_at - r.opened_at).total_seconds() / 60 if r.opened_at else None,
                             "exit_reason": r.exit_reason},
             "orders": [{k: (fmt(v) if isinstance(v, Decimal) else iso(v) if isinstance(v, datetime) else v)
                         for k, v in o.items()} for o in orders],
             "action_signals": [{k: iso(v) if isinstance(v, datetime) else v for k, v in s.items()} for s in actions],
             "data_warnings": warnings}
        if include_events:
            t["events"] = [{"ts": iso(e.ts), "event_type": e.event_type, "payload": e.payload} for e in c.execute(
                text("SELECT * FROM position_events WHERE position_id=:p ORDER BY id"), {"p": r.id})]
        trades.append(t)
    n = len(trades)
    return {"schema_version": "cpos.trade-retro.v1", "generated_at": iso(now), "quote_currency": "USDC",
            "symbol_filter": base_of(symbol) if symbol else None,
            "period": {"start_date": start_d.isoformat(), "end_date": end_d.isoformat(), "timezone": tz,
                       "start_inclusive": iso(a), "end_exclusive": iso(b), "selection": "closed_at"},
            "summary": {"trades": n, "wins": wins, "win_rate_pct": fmt(Decimal(wins) / n * 100) if n else None,
                        "net_pnl": fmt(pnl_sum)},
            "definitions": {"net_pnl": "Realisierter Gewinn in USDC nach Gebuehren (BNB zum Fill-Kurs umgerechnet)",
                            "net_r_multiple": "net_pnl / (r_unit * Menge): Gewinn in Vielfachen des Verlusts "
                                              "bis zum Anfangsstop in USDC"},
            "trades": trades}
