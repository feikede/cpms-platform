"""Dezimal-Mathematik (ln, sqrt, tanh, Median) ohne Umweg ueber float."""
from __future__ import annotations

from decimal import Decimal

ZERO = Decimal(0)
ONE = Decimal(1)


def ln(x: Decimal) -> Decimal:
    return x.ln()


def sqrt(x: Decimal | int) -> Decimal:
    return Decimal(x).sqrt()


def tanh(x: Decimal) -> Decimal:
    if x > 20:
        return ONE
    if x < -20:
        return -ONE
    e = (2 * x).exp()
    return (e - 1) / (e + 1)


def clamp(x: Decimal, lo: Decimal, hi: Decimal) -> Decimal:
    return max(lo, min(hi, x))


def median(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    mid = n // 2
    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2
