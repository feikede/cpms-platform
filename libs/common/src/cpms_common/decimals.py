"""Dezimalhilfen. Betraege und Mengen nie als float verarbeiten."""
from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation, getcontext

getcontext().prec = 40

ZERO = Decimal(0)
ONE = Decimal(1)


def D(value) -> Decimal:
    """Wandelt str/int/Decimal in Decimal. float nur ueber str (repr), um Binaerartefakte zu vermeiden."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(repr(value))
    if value is None:
        raise InvalidOperation("None ist keine Zahl")
    return Decimal(str(value))


def floor_to_step(value: Decimal, step: Decimal) -> Decimal:
    """Rundet auf ein Raster ab (z. B. Mengenraster der Boerse)."""
    if step <= 0:
        return value
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def round_to(value: Decimal, places: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def fmt(value: Decimal | None) -> str | None:
    """Dezimal als String ohne Exponentenschreibweise, ueberfluessige Nullen entfernt."""
    if value is None:
        return None
    v = D(value)
    if v == 0:
        return "0"
    s = format(v.normalize(), "f")
    return s


def fmt_places(value: Decimal | None, places: int) -> str | None:
    if value is None:
        return None
    return format(round_to(D(value), places), "f")
