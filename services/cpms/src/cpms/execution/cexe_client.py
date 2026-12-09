"""HTTP-Client fuer CEXE (specs/cexe_openapi.yml, 1.1.0)."""
from __future__ import annotations

from dataclasses import dataclass

import httpx


class CexeTimeout(Exception):
    """Ausgang unbekannt (Timeout/Verbindungsabbruch nach dem Senden)."""


class CexeUnreachable(Exception):
    """Verbindung kam nicht zustande (sicher nicht gesendet)."""


@dataclass
class CexeResponse:
    status_code: int
    body: dict

    @property
    def reject_reason(self) -> str | None:
        return self.body.get("reject_reason") if isinstance(self.body, dict) else None


class CexeClient:
    def __init__(self, base_url: str = "http://cexe:8099", client: httpx.Client | None = None, timeout: float = 10):
        self.client = client or httpx.Client(base_url=base_url, timeout=timeout)

    def _do(self, method: str, path: str, **kw) -> CexeResponse:
        try:
            r = self.client.request(method, path, **kw)
        except httpx.ConnectError as e:
            raise CexeUnreachable(str(e)) from e
        except (httpx.TimeoutException, httpx.RemoteProtocolError, httpx.ReadError) as e:
            raise CexeTimeout(str(e)) from e
        try:
            body = r.json()
        except ValueError:
            body = {"error": r.text[:500]}
        return CexeResponse(r.status_code, body)

    def submit(self, order: dict) -> CexeResponse:
        return self._do("POST", "/orders", json=order)

    def get(self, client_order_id: str) -> CexeResponse:
        return self._do("GET", f"/orders/{client_order_id}")

    def cancel(self, client_order_id: str) -> CexeResponse:
        return self._do("DELETE", f"/orders/{client_order_id}")

    def raw(self, client_order_id: str) -> CexeResponse:
        return self._do("GET", f"/orders/{client_order_id}/raw")

    def balances(self) -> CexeResponse:
        return self._do("GET", "/balances")

    def ready(self) -> CexeResponse:
        return self._do("GET", "/ready")

    def config(self) -> CexeResponse:
        return self._do("GET", "/config")
