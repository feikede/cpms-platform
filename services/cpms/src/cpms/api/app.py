"""CPOS-kompatible REST-API von CPMS (specs/cpos_openapi.yml 1.0.0), Port 8098, Netz-Alias cpos-api.

Die API enthaelt keine Handelslogik: POST /v1/signals prueft nur das Schema, speichert PENDING und antwortet 202.
Baskets sind deprecated: Felder werden angenommen und gespeichert, aber nicht ausgewertet.
"""
from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse as _StarletteJSON, PlainTextResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.engine import Engine
from fastapi.middleware.cors import CORSMiddleware

from cpms_common.config import env_list
from cpms_common.db import make_engine
from cpms_common.decimals import fmt
from cpms_common.migrate import apply_migrations, find_migrations_dir
from cpms_common.quotes import QuoteReader
from cpms_common.symbols import base_of, to_binance
from cpms_common.timeutil import iso, parse_iso, utcnow

from .. import repo
from ..params import RiskParams, load_params
from ..portfolio import snapshot
from ..settings import Settings
from .retro import trades_retro


def finite_json(v):
    """Ersetzt nicht endliche floats (inf, -inf, nan) rekursiv durch None.

    JSON kennt kein Infinity/NaN; Starlette rendert mit allow_nan=False und bricht sonst mit 500 ab.
    FastAPI wandelt Decimal vor dem Rendern in float um, Decimal('Infinity') wird dabei zu inf.
    """
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, dict):
        return {k: finite_json(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [finite_json(x) for x in v]
    return v


def has_non_finite(v) -> bool:
    if isinstance(v, float):
        return not math.isfinite(v)
    if isinstance(v, dict):
        return any(has_non_finite(x) for x in v.values())
    if isinstance(v, (list, tuple)):
        return any(has_non_finite(x) for x in v)
    return False


class JSONResponse(_StarletteJSON):
    """Standard-Antwortklasse der API: Sicherheitsnetz gegen inf/nan in jeder Antwort."""

    def render(self, content) -> bytes:
        return super().render(finite_json(content))


def _param_value(v):
    if isinstance(v, Decimal):
        return fmt(v) if v.is_finite() else str(v)       # unbegrenzt: "Infinity" (wie in risk_params gespeichert)
    if isinstance(v, (list, tuple)):
        return [_param_value(x) for x in v]
    return v


def jsonable_params(p: RiskParams) -> dict:
    """Risikoparameter fuer /v1/config: Dezimalzahlen als Strings, auch in Listen (k_steps, trend_weights).

    Die Ausgabe laesst sich mit params.from_dict wieder einlesen (Sicherung vor Parameteraenderungen).
    """
    return {k: _param_value(v) for k, v in p.__dict__.items()}


class SignalRequest(BaseModel):
    signal_id: str = Field(min_length=1, max_length=200)
    signal_ts: datetime
    symbol: str = Field(min_length=1, max_length=20)
    side: Literal["LONG", "SHORT"]
    strategy: str | None = None
    basket_id: str | None = Field(default=None, json_schema_extra={"deprecated": True},
                                  description="deprecated: wird gespeichert, aber nicht ausgewertet")
    peers: list[str] | None = Field(default=None, json_schema_extra={"deprecated": True},
                                    description="deprecated: wird gespeichert, aber nicht ausgewertet")
    validation: Literal["CONFIRM", "DOWNGRADE", "VETO"] | None = None
    ttl_sec: int | None = Field(default=None, ge=1)
    metrics: dict | None = None
    notes: str | None = None

    @field_validator("metrics")
    @classmethod
    def _metrics_finite(cls, v):
        # Python liest Infinity/NaN aus JSON als float; jsonb in PostgreSQL lehnt sie ab (sonst 500)
        if has_non_finite(v):
            raise ValueError("Infinity/NaN ist in JSON nicht zulaessig")
        return v


class ResumeBody(BaseModel):
    reset_halt: bool = False


class StopBody(BaseModel):
    stop_price: str


def err(status: int, msg: str, detail=None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": msg, "detail": detail})


def d(v) -> str | None:
    return fmt(Decimal(v)) if v is not None else None


def create_app(settings: Settings | None = None, engine: Engine | None = None, quotes_engine: Engine | None = None,
               migrate: bool = True, clock=utcnow) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = engine or make_engine(settings.db_url)
    quotes = QuoteReader(quotes_engine or make_engine(settings.quotes_db_url))
    if migrate:
        apply_migrations(engine, find_migrations_dir(__file__))
    app = app = FastAPI(title="CPMS (CPOS-API)", version="1.0.0", default_response_class=JSONResponse)
    origins = env_list("CPMS_CORS_ORIGINS", "")
    if origins:
        app.add_middleware(CORSMiddleware, allow_origins=origins,
                           allow_methods=["GET", "POST", "PUT", "DELETE"],
                           allow_headers=["*"])

    @app.middleware("http")
    async def body_limit(request: Request, call_next):
        cl = request.headers.get("content-length")
        if cl and int(cl) > settings.api_max_body_bytes:
            return err(413, "Request-Body zu gross")
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    async def _val(_r: Request, e: RequestValidationError):
        return err(400, "Schemaverletzung", [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()])

    # --- Signale --------------------------------------------------------------------------
    @app.post("/v1/signals", status_code=202)
    def post_signal(s: SignalRequest):
        sym = base_of(s.symbol)
        ts = s.signal_ts if s.signal_ts.tzinfo else s.signal_ts.replace(tzinfo=UTC)
        with engine.begin() as c:
            row = c.execute(text(
                "INSERT INTO signals(signal_id, received_at, signal_ts, symbol, side, strategy, basket_id, peers, "
                "validation, ttl_sec, metrics, notes, payload) VALUES (:id, :ra, :ts, :sym, :side, :st, :b, "
                "CAST(:peers AS jsonb), :v, :ttl, CAST(:m AS jsonb), :n, CAST(:p AS jsonb)) "
                "ON CONFLICT (signal_id) DO NOTHING RETURNING received_at"),
                {"id": s.signal_id, "ra": clock(), "ts": ts, "sym": sym, "side": s.side, "st": s.strategy,
                 "b": s.basket_id, "peers": repo.dumps(s.peers) if s.peers is not None else None, "v": s.validation,
                 "ttl": s.ttl_sec, "m": repo.dumps(s.metrics) if s.metrics is not None else None, "n": s.notes,
                 "p": s.model_dump_json()}).first()
            if row is None:
                orig = c.execute(text("SELECT status, reason_code FROM signals WHERE signal_id=:i"),
                                 {"i": s.signal_id}).first()
                return JSONResponse(status_code=200, content={
                    "signal_id": s.signal_id, "status": "DUPLICATE", "original_status": orig.status,
                    "original_reason_code": orig.reason_code})
        return {"signal_id": s.signal_id, "status": "PENDING", "queued_at": iso(row.received_at)}

    def signal_record(r) -> dict:
        return {"id": r.id, "signal_id": r.signal_id, "received_at": iso(r.received_at), "signal_ts": iso(r.signal_ts),
                "symbol": r.symbol, "side": r.side, "strategy": r.strategy, "basket_id": r.basket_id,
                "validation": r.validation, "status": r.status, "reason_code": r.reason_code,
                "decided_at": iso(r.decided_at), "position_id": r.position_id, "order_id": r.order_id,
                "metrics": r.metrics}

    def since_param(since: str | None, default_days: int = 7) -> datetime:
        if since is None:
            return clock() - timedelta(days=default_days)
        return parse_iso(since)

    @app.get("/v1/signals")
    def list_signals(since: str | None = None, status: str | None = None, symbol: str | None = None):
        try:
            sql, p = "SELECT * FROM signals WHERE received_at >= :s", {"s": since_param(since)}
        except ValueError:
            return err(400, "since ungueltig")
        if status:
            sql += " AND status=:st"
            p["st"] = status
        if symbol:
            sql += " AND symbol=:sym"
            p["sym"] = base_of(symbol)
        with engine.connect() as c:
            rows = c.execute(text(sql + " ORDER BY id DESC LIMIT 1000"), p).all()
        return {"signals": [signal_record(r) for r in rows]}

    @app.get("/v1/signals/{signal_id}")
    def get_signal(signal_id: str):
        with engine.connect() as c:
            r = c.execute(text("SELECT * FROM signals WHERE signal_id=:i"), {"i": signal_id}).first()
        if r is None:
            return err(404, "Signal unbekannt")
        return signal_record(r)

    # --- Positionen und Orders --------------------------------------------------------------
    def position_body(c, r, snap_nav: Decimal | None = None, crypto: Decimal | None = None) -> dict:
        q = quotes.latest(to_binance(r.symbol))
        bid = q.bid if q else None
        qty = Decimal(r.qty)
        notional = qty * bid if bid is not None else None
        e = Decimal(r.avg_entry_price) if r.avg_entry_price is not None else None
        upnl = (bid - e) * qty if (bid is not None and e is not None and r.state in ("OPEN", "EXIT_PENDING")) else None
        r_unit = Decimal(r.r_unit or 0)
        held = None
        if r.opened_at:
            end = r.closed_at or clock()
            held = int((end - r.opened_at).total_seconds() // 60)
        return {
            "id": r.id, "symbol": r.symbol, "state": r.state, "qty": d(qty), "avg_entry_price": d(e),
            "current_bid": d(bid), "notional": d(notional),
            "weight_of_nav_pct": d(notional / snap_nav * 100) if notional is not None and snap_nav else None,
            "weight_of_crypto_pct": d(notional / crypto * 100) if notional is not None and crypto else None,
            "initial_stop_price": d(r.initial_stop_price), "stop_price": d(r.stop_price), "stop_kind": r.stop_kind,
            "high_water_price": d(r.high_water_price), "r_unit": d(r_unit), "unrealized_pnl": d(upnl),
            "unrealized_pnl_pct": d(upnl / (e * qty) * 100) if upnl is not None and e and qty else None,
            "unrealized_r": d((bid - e) / r_unit) if upnl is not None and r_unit > 0 else None,
            "bars_held": held or 0, "sigma_bar": d(r.sigma_bar), "basket_id": None,
            "entry_signal_id": r.entry_signal_id, "exit_reason": r.exit_reason, "realized_pnl": d(r.realized_pnl),
            "opened_at": iso(r.opened_at), "closed_at": iso(r.closed_at)}

    def order_body(o) -> dict:
        return {"id": o.id, "client_order_id": o.client_order_id, "exchange_order_id": o.exchange_order_id,
                "position_id": o.position_id, "symbol": o.symbol, "side": o.side, "order_type": o.order_type,
                "intent": o.intent, "requested_quote": d(o.requested_quote), "requested_base": d(o.requested_base),
                "limit_price": d(o.limit_price), "status": o.status, "filled_base": d(o.filled_base),
                "filled_quote": d(o.filled_quote), "avg_fill_price": d(o.avg_fill_price), "fees": d(o.fees),
                "reject_reason": o.reject_reason, "attempts": o.attempts, "created_at": iso(o.created_at),
                "updated_at": iso(o.updated_at)}

    def events_of(c, pid: int) -> list[dict]:
        return [{"ts": iso(e.ts), "source": e.source, "event_type": e.event_type, "payload": e.payload}
                for e in c.execute(text("SELECT * FROM position_events WHERE position_id=:p ORDER BY id"), {"p": pid})]

    def full_position(c, r) -> dict:
        p = load_params(c)
        snap = snapshot(c, quotes, p)
        body = position_body(c, r, snap.equity, snap.crypto_value)
        body["events"] = events_of(c, r.id)
        body["orders"] = [order_body(o) for o in c.execute(
            text("SELECT * FROM orders WHERE position_id=:p ORDER BY id"), {"p": r.id})]
        return body

    @app.get("/v1/positions")
    def positions(state: str | None = None, since: str | None = None):
        sql, p = "SELECT * FROM positions WHERE 1=1", {}
        if state:
            sql += " AND state=:st"
            p["st"] = state
        else:
            sql += " AND (state IN ('ENTRY_PENDING','OPEN','EXIT_PENDING','ERROR') OR closed_at >= :s)"
            p["s"] = since_param(since, 1)
        with engine.connect() as c:
            snap = snapshot(c, quotes, load_params(c))
            rows = c.execute(text(sql + " ORDER BY id DESC LIMIT 1000"), p).all()
            return {"positions": [position_body(c, r, snap.equity, snap.crypto_value) for r in rows]}

    @app.get("/v1/positions/{symbol}")
    def position_by_symbol(symbol: str):
        with engine.connect() as c:
            r = c.execute(text("SELECT * FROM positions WHERE symbol=:s ORDER BY (state IN "
                               "('ENTRY_PENDING','OPEN','EXIT_PENDING','ERROR')) DESC, id DESC LIMIT 1"),
                          {"s": base_of(symbol)}).first()
            if r is None:
                return err(404, "keine Position")
            return full_position(c, r)

    @app.get("/v1/position/{pid}")
    def position_by_id(pid: int):
        with engine.connect() as c:
            r = c.execute(text("SELECT * FROM positions WHERE id=:i"), {"i": pid}).first()
            if r is None:
                return err(404, "keine Position")
            return full_position(c, r)

    @app.get("/v1/orders")
    def orders(since: str | None = None, status: str | None = None):
        sql, p = "SELECT * FROM orders WHERE created_at >= :s", {"s": since_param(since, 1)}
        if status:
            sql += " AND status=:st"
            p["st"] = status
        with engine.connect() as c:
            return {"orders": [order_body(o) for o in c.execute(text(sql + " ORDER BY id DESC LIMIT 1000"), p)]}

    @app.get("/v1/trades/retro")
    def retro(start_date: str | None = None, end_date: str | None = None, days: int = Query(7, ge=1),
              timezone: str = "UTC", symbol: str | None = None, include_events: bool = False):
        try:
            with engine.connect() as c:
                return trades_retro(c, clock(), start_date, end_date, days, timezone, symbol, include_events)
        except ValueError as e:
            return err(400, str(e))

    # --- Zustand und NAV ------------------------------------------------------------------
    @app.get("/v1/state")
    def state():
        now = clock()
        with engine.connect() as c:
            p = load_params(c)
            snap = snapshot(c, quotes, p)
            peak = Decimal(repo.kv_get(c, "peak_nav", "0") or "0")
            hb = repo.kv_get(c, "worker_heartbeat")
            last_rec = repo.kv_get(c, "last_reconcile", {}) or {}
            q = quotes.latest("BTCUSDC")
            day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            start_nav = c.execute(text("SELECT nav FROM nav_snapshots WHERE ts >= :d ORDER BY ts LIMIT 1"),
                                  {"d": day}).scalar()
            cooldowns = {r.symbol: iso(r.lt + timedelta(minutes=p.cooldown_min)) for r in c.execute(text(
                "SELECT o.symbol, max(f.ts) lt FROM fills f JOIN orders o ON o.id=f.order_id WHERE o.side='BUY' "
                "GROUP BY o.symbol")) if r.lt and r.lt + timedelta(minutes=p.cooldown_min) > now}
            new_today = c.execute(text("SELECT count(*) FROM positions WHERE opened_at >= :d"), {"d": day}).scalar()
            risk_state = repo.kv_get(c, "risk_state", "ACTIVE")
            reason = repo.kv_get(c, "risk_state_reason")
            stops_row = c.execute(text("SELECT count(*) FROM positions WHERE state='CLOSED' AND realized_pnl < 0 "
                                       "AND closed_at >= :d"), {"d": day}).scalar()
        dd = (1 - snap.equity / peak) * 100 if peak > 0 else Decimal(0)
        budget = p.max_open_risk_pct * snap.equity
        return {
            "as_of": iso(now), "risk_state": risk_state,
            "halt_reason": reason if risk_state in ("HALT_ALL", "HALT_ENTRIES", "PAUSED") else None,
            "degraded_reason": reason if risk_state == "DEGRADED" else None,
            "trading_enabled": risk_state in ("ACTIVE", "DEGRADED"),
            "worker_heartbeat": hb if hb is None else iso(datetime.fromisoformat(hb)),
            "price_data_age_sec": (now - (q.fetched_at or q.minute)).total_seconds() if q else None,
            "nav": {"nav": d(snap.equity), "usdc_free": d(snap.usdc_free), "crypto_value": d(snap.crypto_value),
                    "invested_pct": d(snap.invested_pct), "peak_nav": d(peak), "drawdown_pct": d(dd),
                    "daily_pnl_pct": d((snap.equity / Decimal(start_nav) - 1) * 100) if start_nav else "0"},
            "risk": {"risk_used": d(snap.open_risk), "risk_budget": d(budget),
                     "risk_used_pct_of_budget": d(snap.open_risk / budget * 100) if budget > 0 else "0"},
            "positions_open": snap.open_positions, "positions_by_basket": {}, "cooldowns": cooldowns,
            "degraded_feeds": ["BTCUSDC"] if risk_state == "DEGRADED" else [],
            "new_positions_today": new_today, "consecutive_stops": stops_row,
            "last_reconcile": last_rec.get("ts") and iso(datetime.fromisoformat(last_rec["ts"])),
            "last_reconcile_drift_pct": last_rec.get("drift_pct")}

    @app.get("/v1/nav")
    def nav():
        with engine.connect() as c:
            snap = snapshot(c, quotes, load_params(c))
        return {"as_of": iso(clock()), "nav": d(snap.equity), "usdc_free": d(snap.usdc_free),
                "crypto_value": d(snap.crypto_value), "risk_used": d(snap.open_risk),
                "breakdown": {k: {"qty": d(v["qty"]), "bid": d(v["bid"]), "notional": d(v["value"])}
                              for k, v in snap.by_symbol.items()}}

    @app.get("/v1/nav/history")
    def nav_history(since: str | None = None):
        with engine.connect() as c:
            rows = c.execute(text("SELECT * FROM nav_snapshots WHERE ts >= :s ORDER BY ts"),
                             {"s": since_param(since, 7)}).all()
        return {"snapshots": [{"ts": iso(r.ts), "usdc_free": d(r.usdc_free), "crypto_value": d(r.crypto_value),
                               "nav": d(r.nav), "invested_pct": d(r.invested_pct), "drawdown_pct": d(r.drawdown_pct),
                               "risk_used": d(r.risk_used)} for r in rows]}

    # --- Steuerung ------------------------------------------------------------------------
    @app.post("/v1/control/pause")
    def pause():
        with engine.begin() as c:
            repo.kv_set(c, "paused", True)
            repo.kv_set(c, "risk_state", "PAUSED")
        return {"risk_state": "PAUSED"}

    @app.post("/v1/control/resume")
    def resume(body: ResumeBody | None = None):
        body = body or ResumeBody()
        with engine.begin() as c:
            if repo.kv_get(c, "halt_all") and not body.reset_halt:
                return err(409, "HALT_ALL aktiv: Fortsetzen nur mit reset_halt=true")
            repo.kv_set(c, "paused", False)
            repo.kv_set(c, "halt_all", None)
            repo.kv_set(c, "streak_reset_at", clock().isoformat())
            if body.reset_halt:
                snap = snapshot(c, quotes, load_params(c))
                repo.kv_set(c, "peak_nav", str(snap.equity))
            repo.kv_set(c, "risk_state", "ACTIVE")
        return {"risk_state": "ACTIVE"}

    def command(cmd: str, symbol: str | None = None):
        with engine.begin() as c:
            cid = c.execute(text("INSERT INTO control_commands(command, symbol) VALUES (:c, :s) RETURNING id"),
                            {"c": cmd, "s": symbol}).scalar()
        return JSONResponse(status_code=202, content={"command": cmd, "id": cid, "status": "PENDING"})

    @app.post("/v1/control/flatten")
    def flatten():
        return command("FLATTEN_ALL")

    @app.post("/v1/control/flatten/{symbol}")
    def flatten_symbol(symbol: str):
        return command("FLATTEN_SYMBOL", base_of(symbol))

    @app.post("/v1/control/reconcile")
    def force_reconcile():
        return command("RECONCILE")

    @app.post("/v1/control/positions/{symbol}/stop")
    def raise_stop(symbol: str, body: StopBody):
        try:
            new = Decimal(body.stop_price)
        except Exception:  # noqa: BLE001
            return err(400, "stop_price ungueltig")
        with engine.begin() as c:
            r = c.execute(text("SELECT * FROM positions WHERE symbol=:s AND state='OPEN' FOR UPDATE"),
                          {"s": base_of(symbol)}).first()
            if r is None:
                return err(404, "keine offene Position")
            if r.stop_price is not None and new <= Decimal(r.stop_price):
                return err(409, "Ein Stop darf nur angehoben werden")
            q = quotes.latest(to_binance(r.symbol))
            if q is not None and new >= q.bid:
                return err(400, "Stop muss unter dem aktuellen bid liegen")
            c.execute(text("UPDATE positions SET stop_price=:s, stop_kind='MANUAL', updated_at=now() WHERE id=:i"),
                      {"s": new, "i": r.id})
            repo.event(c, r.id, "STOP_RAISED", {"from": d(r.stop_price), "to": d(new), "kind": "MANUAL"}, "MANUAL")
        return {"symbol": r.symbol, "stop_price": d(new), "stop_kind": "MANUAL"}

    # --- Betrieb --------------------------------------------------------------------------
    @app.get("/v1/health")
    def health():
        return {"status": "ok"}

    @app.get("/v1/ready")
    def ready():
        problems = []
        now = clock()
        try:
            with engine.connect() as c:
                hb = repo.kv_get(c, "worker_heartbeat")
            if not hb or (now - datetime.fromisoformat(hb)).total_seconds() > 60:
                problems.append("Worker-Heartbeat aelter als 60 s")
        except Exception as e:  # noqa: BLE001
            problems.append(f"DB: {e}")
        try:
            q = quotes.latest("BTCUSDC")
            if q is None or (now - (q.fetched_at or q.minute)).total_seconds() > 180:
                problems.append("Kurse aelter als 3 min")
        except Exception as e:  # noqa: BLE001
            problems.append(f"Kurs-DB: {e}")
        return JSONResponse(status_code=200 if not problems else 503,
                            content={"ready": not problems, "problems": problems})

    @app.get("/v1/config")
    def config():
        with engine.connect() as c:
            p = load_params(c)
            mode = repo.kv_get(c, "cexe_mode")
        return {"service": "cpms", "api": "cpos 1.0.0", "cexe_url": settings.cexe_url, "cexe_mode": mode,
                "allowed_symbols": [s for s in settings.allowed_symbols if s != "BNB"], "never_trade": ["BNB"],
                "baskets": "deprecated", "risk_params_version": p.version,
                "risk_params": jsonable_params(p)}

    @app.get("/v1/alerts")
    def alerts(since: str | None = None, acknowledged: str | None = None):
        sql, p = "SELECT * FROM alerts WHERE ts >= :s", {"s": since_param(since, 7)}
        if acknowledged in ("true", "false"):
            sql += " AND acknowledged=:a"
            p["a"] = acknowledged == "true"
        with engine.connect() as c:
            rows = c.execute(text(sql + " ORDER BY id DESC LIMIT 1000"), p).all()
        return {"alerts": [{"id": r.id, "ts": iso(r.ts), "severity": r.severity, "code": r.code, "message": r.message,
                            "context": r.context, "acknowledged": r.acknowledged} for r in rows]}

    @app.post("/v1/alerts/{alert_id}/ack")
    def ack(alert_id: int):
        with engine.begin() as c:
            n = c.execute(text("UPDATE alerts SET acknowledged=true, ack_at=now() WHERE id=:i"), {"i": alert_id}).rowcount
        if not n:
            return err(404, "Alert unbekannt")
        return {"id": alert_id, "acknowledged": True}

    @app.get("/v1/metrics", response_class=PlainTextResponse)
    def metrics():
        lines = []
        with engine.connect() as c:
            for r in c.execute(text("SELECT status, count(*) n FROM signals GROUP BY status")):
                lines.append(f'cpos_signals_total{{status="{r.status}"}} {r.n}')
            for r in c.execute(text("SELECT internal_reason, count(*) n FROM signals WHERE internal_reason LIKE "
                                    "'BULL_TRAP:%' GROUP BY internal_reason")):
                lines.append(f'cpos_bull_trap_total{{sub="{r.internal_reason.split(":", 1)[1]}"}} {r.n}')
            n_open = c.execute(text("SELECT count(*) FROM positions WHERE state='OPEN'")).scalar()
            lines.append(f"cpos_positions_open {n_open}")
            nav = c.execute(text("SELECT nav FROM nav_snapshots ORDER BY ts DESC LIMIT 1")).scalar()
            if nav is not None:
                lines.append(f"cpos_nav_usdc {nav}")
            pend = c.execute(text("SELECT count(*) FROM outbox WHERE sent_at IS NULL AND NOT dead")).scalar()
            lines.append(f"cpos_outbox_pending {pend}")
            st = repo.kv_get(c, "risk_state", "ACTIVE")
            for s_ in ("ACTIVE", "DEGRADED", "HALT_ENTRIES", "HALT_ALL", "PAUSED"):
                lines.append(f'cpos_risk_state{{state="{s_}"}} {1 if s_ == st else 0}')
            hb = repo.kv_get(c, "worker_heartbeat")
            if hb:
                lines.append(f"cpos_worker_heartbeat_age_seconds {(clock() - datetime.fromisoformat(hb)).total_seconds():.1f}")
        q = quotes.latest("BTCUSDC")
        if q:
            lines.append(f"cpos_price_age_seconds {(clock() - (q.fetched_at or q.minute)).total_seconds():.1f}")
        return "\n".join(lines) + "\n"

    return app


def get_app() -> FastAPI:   # uvicorn --factory cpms.api.app:get_app
    from cpms_common.logs import setup_logging
    setup_logging("cpms-api")
    return create_app()
