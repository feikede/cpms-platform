"""Persistenz von Orders, Fills und Rohdaten (DB cexe)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection

from cpms_common.decimals import fmt
from cpms_common.timeutil import iso, utcnow

from .models import ExecResult, Fill, OrderRequest


def request_hash(req: OrderRequest) -> str:
    payload = req.model_dump(exclude_none=True)
    for k in ("quote_size", "base_size", "limit_price"):
        if k in payload:
            payload[k] = fmt(Decimal(payload[k]))
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def get_order(conn: Connection, coid: str):
    return conn.execute(text("SELECT * FROM orders WHERE client_order_id=:c"), {"c": coid}).mappings().first()


def insert_order(conn: Connection, req: OrderRequest, mode: str, status: str,
                 fill_after: datetime | None = None) -> None:
    conn.execute(text(
        "INSERT INTO orders(client_order_id, mode, request_hash, request, product_id, side, type, status, fill_after) "
        "VALUES (:c, :m, :h, CAST(:r AS jsonb), :p, :s, :t, :st, :fa)"),
        {"c": req.client_order_id, "m": mode, "h": request_hash(req), "r": req.model_dump_json(exclude_none=True),
         "p": req.product_id, "s": req.side, "t": req.type, "st": status, "fa": fill_after})


def delete_order(conn: Connection, coid: str) -> None:
    conn.execute(text("DELETE FROM raw_responses WHERE client_order_id=:c"), {"c": coid})
    conn.execute(text("DELETE FROM orders WHERE client_order_id=:c"), {"c": coid})


def apply_result(conn: Connection, coid: str, res: ExecResult) -> None:
    """Speichert Status, neue Fills (idempotent ueber fill_id) und Rohdaten; rechnet Summen neu."""
    for f in res.fills:
        conn.execute(text(
            "INSERT INTO fills(fill_id, client_order_id, exchange_trade_id, ts, ts_source, base, price, quote, fee, fee_asset) "
            "VALUES (:id, :c, :x, :ts, :tss, :b, :p, :q, :f, :fa) ON CONFLICT (fill_id) DO NOTHING"),
            {"id": f.fill_id, "c": coid, "x": f.exchange_trade_id, "ts": f.ts, "tss": f.ts_source, "b": f.base,
             "p": f.price, "q": f.quote, "f": f.fee, "fa": f.fee_asset})
    for endpoint, payload in res.raw:
        conn.execute(text("INSERT INTO raw_responses(client_order_id, endpoint, payload, sha256) VALUES (:c,:e,:p,:h)"),
                     {"c": coid, "e": endpoint, "p": payload, "h": hashlib.sha256(payload.encode()).hexdigest()})
    agg = conn.execute(text("SELECT coalesce(sum(base),0) b, coalesce(sum(quote),0) q, coalesce(sum(fee),0) f "
                            "FROM fills WHERE client_order_id=:c"), {"c": coid}).one()
    by_asset = {r.fee_asset or "UNKNOWN": fmt(Decimal(r.s)) for r in conn.execute(text(
        "SELECT fee_asset, sum(fee) s FROM fills WHERE client_order_id=:c GROUP BY fee_asset"), {"c": coid})}
    avg = (Decimal(agg.q) / Decimal(agg.b)) if Decimal(agg.b) > 0 else None
    conn.execute(text(
        "UPDATE orders SET status=:s, exchange_order_id=coalesce(:x, exchange_order_id), filled_base=:b, "
        "filled_quote=:q, avg_fill_price=:avg, fees=:f, fees_by_asset=CAST(:fba AS jsonb), "
        "reject_reason=coalesce(:rr, reject_reason), updated_at=now() WHERE client_order_id=:c"),
        {"s": res.status, "x": res.exchange_order_id, "b": agg.b, "q": agg.q, "avg": avg, "f": agg.f,
         "fba": json.dumps(by_asset), "rr": res.reject_reason, "c": coid})


def set_status(conn: Connection, coid: str, status: str, reject_reason: str | None = None) -> None:
    conn.execute(text("UPDATE orders SET status=:s, reject_reason=coalesce(:r, reject_reason), updated_at=now() "
                      "WHERE client_order_id=:c"), {"s": status, "r": reject_reason, "c": coid})


def fills_of(conn: Connection, coid: str) -> list:
    return conn.execute(text("SELECT * FROM fills WHERE client_order_id=:c ORDER BY ts NULLS LAST, fill_id"),
                        {"c": coid}).mappings().all()


def order_status_body(conn: Connection, coid: str) -> dict | None:
    """OrderStatus gemaess CEXE 1.1.0 (alle 1.0-Felder unveraendert, neue Felder zusaetzlich)."""
    o = get_order(conn, coid)
    if o is None:
        return None
    fills = fills_of(conn, coid)
    return {
        "client_order_id": o["client_order_id"],
        "exchange_order_id": o["exchange_order_id"],
        "status": o["status"],
        "filled_base": fmt(o["filled_base"]),
        "filled_quote": fmt(o["filled_quote"]),
        "avg_fill_price": fmt(o["avg_fill_price"]) if o["avg_fill_price"] is not None else None,
        "fees": fmt(o["fees"]),
        "fees_by_asset": o["fees_by_asset"] or {},
        "reject_reason": o["reject_reason"],
        "updated_at": iso(o["updated_at"]),
        "fills": [{
            "fill_id": f["fill_id"], "ts": iso(f["ts"]), "base": fmt(f["base"]), "price": fmt(f["price"]),
            "fee": fmt(f["fee"]), "fee_asset": f["fee_asset"], "exchange_trade_id": f["exchange_trade_id"],
            "quote": fmt(f["quote"]), "ts_source": f["ts_source"]} for f in fills],
    }


def raw_body(conn: Connection, coid: str) -> list[dict]:
    rows = conn.execute(text("SELECT received_at, endpoint, payload, sha256 FROM raw_responses "
                             "WHERE client_order_id=:c ORDER BY id"), {"c": coid}).mappings().all()
    return [{"received_at": iso(r["received_at"]), "endpoint": r["endpoint"], "payload": r["payload"],
             "sha256": r["sha256"]} for r in rows]


def list_orders(conn: Connection, open_only: bool, hours: int) -> list[str]:
    sql = "SELECT client_order_id FROM orders WHERE created_at >= now() - make_interval(hours => :h)"
    if open_only:
        sql += " AND status NOT IN ('FILLED','CANCELLED','REJECTED','EXPIRED')"
    return [r[0] for r in conn.execute(text(sql + " ORDER BY created_at"), {"h": hours})]


def now() -> datetime:
    return utcnow()
