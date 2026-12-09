"""Technische Einstellungen (Umgebung). Fachliche Parameter stehen in params.py / Tabelle risk_params."""
from __future__ import annotations

from dataclasses import dataclass, field

from cpms_common.config import env, env_int, env_list


@dataclass
class Settings:
    db_url: str = ""
    quotes_db_url: str = ""
    cexe_url: str = "http://cexe:8099"
    tax_ledger_url: str | None = "http://tax-ledger:8000"
    exchange: str = "binance"
    account_id: str = "binance-main"
    allowed_symbols: list[str] = field(default_factory=lambda: ["BTC", "ETH", "SOL"])
    tick_sec: float = 2.0
    reconcile_every_sec: int = 300
    nav_every_sec: int = 60
    order_poll_sec: float = 2.0
    market_order_timeout_sec: int = 60
    ioc_buffer_sec: int = 10
    max_unknown_sec: int = 300
    cexe_timeout_sec: float = 10.0
    retry_backoff_sec: tuple[int, ...] = (1, 2, 4, 8, 16)
    outbox_alert_after_sec: int = 3600
    api_max_body_bytes: int = 16384
    start_equity_usdc: str = "5000"

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            db_url=env("CPMS_DB_URL", required=True),
            quotes_db_url=env("QUOTES_DB_URL", required=True),
            cexe_url=env("CEXE_URL", "http://cexe:8099"),
            tax_ledger_url=env("TAX_LEDGER_URL", "http://tax-ledger:8000"),
            exchange=env("EXCHANGE", "binance"),
            account_id=env("ACCOUNT_ID", "binance-main"),
            allowed_symbols=[s.upper() for s in env_list("ALLOWED_SYMBOLS", "BTC,ETH,SOL")],
            tick_sec=float(env("WORKER_TICK_SEC", "2")),
            reconcile_every_sec=env_int("RECONCILE_EVERY_SEC", 300),
            api_max_body_bytes=env_int("API_MAX_BODY_BYTES", 16384),
        )
