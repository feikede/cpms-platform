from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal

from cpms_common.config import env, env_decimal, env_float, env_int

from .models import ProductRules

# Startwerte bis zum Laden der echten Filter (LIVE: exchangeInfo). Binance-Mindestorderwert fuer USDC-Paare ca. 5 USDC.
DEFAULT_PRODUCTS = {
    "BTC-USDC": ("0.00001", "5"),
    "ETH-USDC": ("0.0001", "5"),
    "SOL-USDC": ("0.001", "5"),
}


@dataclass
class Settings:
    mode: str = "MOCK"
    db_url: str = ""
    quotes_db_url: str = ""
    products: dict[str, ProductRules] = field(default_factory=dict)
    # MOCK
    mock_start_balances: dict[str, Decimal] = field(default_factory=dict)
    mock_fee_rate: Decimal = Decimal("0.00075")      # 0,075 % in BNB (Platzhalter)
    mock_fee_rate_no_bnb: Decimal = Decimal("0.001")  # ohne BNB: 0,1 % im erhaltenen Asset
    mock_slippage_min_bps: float = 1.0
    mock_slippage_max_bps: float = 5.0
    mock_max_price_age_sec: int = 120
    mock_seed: int | None = None
    mock_fault_503: float = 0.0           # Wahrscheinlichkeit: 503 ohne Ausfuehrung
    mock_fault_lost_response: float = 0.0  # ausgefuehrt, Antwort geht "verloren" (503)
    mock_delay_fill_sec: int = 0           # Ausfuehrung erst nach x s (SUBMITTED bis dahin)
    # LIVE
    binance_base_url: str = "https://api.binance.com"
    binance_api_key: str | None = None
    binance_api_secret: str | None = None
    binance_recv_window: int = 5000
    raw_retention_days: int = 90

    @classmethod
    def from_env(cls) -> Settings:
        mode = (env("CEXE_MODE", "MOCK") or "MOCK").upper()
        if mode not in ("LIVE", "MOCK"):
            raise RuntimeError("CEXE_MODE muss LIVE oder MOCK sein")
        prods_json = env("CEXE_PRODUCTS_JSON")
        prods = json.loads(prods_json) if prods_json else {k: {"step_size": a, "min_notional": b}
                                                             for k, (a, b) in DEFAULT_PRODUCTS.items()}
        products = {k: ProductRules(k, Decimal(v["step_size"]), Decimal(v["min_notional"]),
                                    Decimal(v["max_notional"]) if v.get("max_notional") else None)
                    for k, v in prods.items()}
        start = json.loads(env("CEXE_MOCK_START_BALANCES", '{"USDC": "5000", "BNB": "1"}'))
        seed = env("CEXE_MOCK_SEED")
        return cls(
            mode=mode,
            db_url=env("CEXE_DB_URL", required=True),
            quotes_db_url=env("QUOTES_DB_URL", required=(mode == "MOCK")) or "",
            products=products,
            mock_start_balances={k: Decimal(v) for k, v in start.items()},
            mock_fee_rate=env_decimal("CEXE_MOCK_FEE_RATE", "0.00075"),
            mock_slippage_min_bps=env_float("CEXE_MOCK_SLIPPAGE_MIN_BPS", 1.0),
            mock_slippage_max_bps=env_float("CEXE_MOCK_SLIPPAGE_MAX_BPS", 5.0),
            mock_max_price_age_sec=env_int("CEXE_MOCK_MAX_PRICE_AGE_SEC", 120),
            mock_seed=int(seed) if seed else None,
            mock_fault_503=env_float("CEXE_MOCK_FAULT_503", 0.0),
            mock_fault_lost_response=env_float("CEXE_MOCK_FAULT_LOST_RESPONSE", 0.0),
            mock_delay_fill_sec=env_int("CEXE_MOCK_DELAY_FILL_SEC", 0),
            binance_base_url=env("BINANCE_BASE_URL", "https://api.binance.com"),
            binance_api_key=env("BINANCE_API_KEY"),
            binance_api_secret=env("BINANCE_API_SECRET"),
            raw_retention_days=env_int("CEXE_RAW_RETENTION_DAYS", 90),
        )

    def public(self) -> dict:
        """Effektive Konfiguration ohne Geheimnisse (GET /config)."""
        return {
            "mode": self.mode,
            "version": "1.1.0",
            "products": {k: {"step_size": str(v.step_size), "min_notional": str(v.min_notional),
                             "trading_enabled": v.trading_enabled} for k, v in self.products.items()},
            "binance_base_url": self.binance_base_url if self.mode == "LIVE" else None,
            "binance_api_key_set": bool(self.binance_api_key),
            "mock": None if self.mode != "MOCK" else {
                "fee_rate": str(self.mock_fee_rate),
                "slippage_bps": [self.mock_slippage_min_bps, self.mock_slippage_max_bps],
                "max_price_age_sec": self.mock_max_price_age_sec,
                "fault_503": self.mock_fault_503, "fault_lost_response": self.mock_fault_lost_response,
                "delay_fill_sec": self.mock_delay_fill_sec},
        }
