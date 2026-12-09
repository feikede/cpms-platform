"""Fachlogik von CEXE unabhaengig vom Modus: Idempotenz, Validierung, Persistenz."""
from __future__ import annotations

import logging
from decimal import Decimal

from sqlalchemy.engine import Engine

from cpms_common.timeutil import iso, utcnow

from . import store
from .config import Settings
from .models import TERMINAL, BackendRejected, BackendUncertain, BackendUnavailable, OrderRequest

log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(self, status: int, error: str, reject_reason: str | None = None, detail=None):
        super().__init__(error)
        self.status, self.error, self.reject_reason, self.detail = status, error, reject_reason, detail

    def body(self) -> dict:
        return {"error": self.error, "reject_reason": self.reject_reason, "detail": self.detail}


class OrderService:
    def __init__(self, settings: Settings, engine: Engine, backend):
        self.s = settings
        self.engine = engine
        self.backend = backend

    # --- POST /orders --------------------------------------------------------------
    def submit(self, req: OrderRequest) -> dict:
        with self.engine.begin() as c:
            existing = store.get_order(c, req.client_order_id)
        if existing is not None:
            if existing["request_hash"] != store.request_hash(req):
                raise ApiError(400, "client_order_id mit anderem Inhalt bereits verwendet",
                               "DUPLICATE_CLIENT_ORDER_ID")
            return self.get(req.client_order_id)   # Idempotenz: Zustand der bestehenden Order
        rules = self._validate(req)
        if self.backend.mode == "MOCK":
            return self._submit_mock(req, rules)
        return self._submit_live(req, rules)

    def _validate(self, req: OrderRequest):
        rules = self.s.products.get(req.product_id)
        if rules is None:
            raise ApiError(400, f"Produkt {req.product_id} unbekannt", "UNKNOWN_PRODUCT")
        if req.side == "BUY" and not req.quote_size:
            raise ApiError(400, "BUY braucht quote_size", "VALIDATION_ERROR")
        if req.side == "SELL" and not req.base_size:
            raise ApiError(400, "SELL braucht base_size", "VALIDATION_ERROR")
        if req.type == "LIMIT_IOC" and not req.limit_price:
            raise ApiError(400, "LIMIT_IOC braucht limit_price", "VALIDATION_ERROR")
        return rules

    def _submit_mock(self, req: OrderRequest, rules) -> dict:
        b = self.backend
        try:
            b.maybe_fault_before()
        except BackendUnavailable as e:
            raise ApiError(503, str(e)) from e
        fill_after = b.fill_after()
        try:
            with self.engine.begin() as c:
                if fill_after is not None:
                    store.insert_order(c, req, "MOCK", "SUBMITTED", fill_after=fill_after)
                else:
                    store.insert_order(c, req, "MOCK", "PENDING")
                    res = b.execute(c, req, rules)
                    store.apply_result(c, req.client_order_id, res)
        except BackendRejected as e:
            with self.engine.begin() as c:
                store.insert_order(c, req, "MOCK", "REJECTED")
                store.set_status(c, req.client_order_id, "REJECTED", e.reason)
            raise ApiError(400, e.detail or e.reason, e.reason) from e
        except BackendUnavailable as e:
            raise ApiError(503, str(e)) from e
        if b.lose_response():
            raise ApiError(503, "MOCK: Antwort verloren (Order wurde ausgefuehrt)")
        return self.get(req.client_order_id)

    def _submit_live(self, req: OrderRequest, rules) -> dict:
        with self.engine.begin() as c:
            store.insert_order(c, req, "LIVE", "PENDING")     # vor dem Senden speichern
        try:
            res = self.backend.execute(None, req, rules)
        except BackendRejected as e:
            with self.engine.begin() as c:
                store.set_status(c, req.client_order_id, "REJECTED", e.reason)
            raise ApiError(400, e.detail or e.reason, e.reason) from e
        except BackendUnavailable as e:
            with self.engine.begin() as c:   # sicher nicht gesendet -> als nie entstanden behandeln
                store.delete_order(c, req.client_order_id)
            raise ApiError(503, str(e)) from e
        except BackendUncertain as e:
            with self.engine.begin() as c:
                store.set_status(c, req.client_order_id, "SUBMITTED")
            raise ApiError(503, f"Ausgang unbekannt, Klaerung per GET: {e}") from e
        with self.engine.begin() as c:
            store.apply_result(c, req.client_order_id, res)
        return self.get(req.client_order_id)

    # --- GET /orders/{id} ----------------------------------------------------------
    def get(self, coid: str) -> dict:
        with self.engine.begin() as c:
            o = store.get_order(c, coid)
            if o is None:
                raise ApiError(404, "client_order_id unbekannt", "UNKNOWN_ORDER")
            if o["status"] not in TERMINAL:
                self._refresh(c, o)
            return store.order_status_body(c, coid)

    def _refresh(self, c, o) -> None:
        if self.backend.mode == "MOCK":
            if o["fill_after"] is not None and utcnow() >= o["fill_after"] and o["status"] == "SUBMITTED":
                req = OrderRequest.model_validate(o["request"])
                try:
                    res = self.backend.execute(c, req, self.s.products[req.product_id])
                except BackendRejected as e:
                    store.set_status(c, o["client_order_id"], "REJECTED", e.reason)
                    return
                except BackendUnavailable:
                    return
                store.apply_result(c, o["client_order_id"], res)
            return
        try:
            res = self.backend.refresh(o)
        except BackendUnavailable as e:
            log.warning("Refresh %s nicht moeglich: %s", o["client_order_id"], e)
            return
        if res is not None:
            store.apply_result(c, o["client_order_id"], res)

    # --- DELETE /orders/{id} -------------------------------------------------------
    def cancel(self, coid: str) -> dict:
        with self.engine.begin() as c:
            o = store.get_order(c, coid)
            if o is None:
                raise ApiError(404, "client_order_id unbekannt", "UNKNOWN_ORDER")
            if o["status"] in TERMINAL:
                return store.order_status_body(c, coid)
            if self.backend.mode == "MOCK":
                store.set_status(c, coid, "CANCELLED")
            else:
                try:
                    res = self.backend.cancel(o)
                except BackendUnavailable as e:
                    raise ApiError(503, str(e)) from e
                if res is not None:
                    store.apply_result(c, coid, res)
            return store.order_status_body(c, coid)

    def balances(self) -> dict:
        try:
            with self.engine.begin() as c:
                bal, holds = self.backend.balances(c)
        except BackendUnavailable as e:
            raise ApiError(503, str(e)) from e
        from cpms_common.decimals import fmt
        clock = getattr(self.backend, "clock", utcnow)
        return {"as_of": iso(clock()), "balances": {k: fmt(v) for k, v in bal.items()},
                "holds": {k: fmt(v) for k, v in holds.items()}}

    def raw(self, coid: str) -> dict:
        with self.engine.begin() as c:
            if store.get_order(c, coid) is None:
                raise ApiError(404, "client_order_id unbekannt", "UNKNOWN_ORDER")
            return {"client_order_id": coid, "mode": self.backend.mode, "responses": store.raw_body(c, coid)}


__all__ = ["OrderService", "ApiError", "Decimal"]
