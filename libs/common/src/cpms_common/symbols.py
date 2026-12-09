"""Abbildung zwischen Base-Asset (API: ETH), Binance-Symbol (ETHUSDC) und CEXE-Produkt (ETH-USDC).

Feste Regeln (Entscheidungen Rainer):
- Quote-Waehrung ist immer USDC.
- BNB wird NIE gehandelt (bezahlt die Binance-Gebuehren), nur beobachtet.
- EURUSDC wird nur fuer die Euro-Umrechnung (tax_ledger, Berichte) abgerufen.
"""
from __future__ import annotations

QUOTE = "USDC"
FEE_ASSET = "BNB"
EUR_SYMBOL = "EURUSDC"
NEVER_TRADE = frozenset({"BNB", "EUR", "USDC"})


def to_binance(base: str) -> str:
    return f"{base.upper()}{QUOTE}"


def to_product(base: str) -> str:
    return f"{base.upper()}-{QUOTE}"


def base_of(symbol_or_product: str) -> str:
    s = symbol_or_product.upper().replace("-", "")
    if s.endswith(QUOTE) and len(s) > len(QUOTE):
        return s[: -len(QUOTE)]
    return s


def product_to_binance(product_id: str) -> str:
    return product_id.replace("-", "").upper()


def binance_to_product(symbol: str) -> str:
    return to_product(base_of(symbol))
