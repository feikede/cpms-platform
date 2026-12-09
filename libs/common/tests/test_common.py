from decimal import Decimal

from cpms_common.decimals import D, floor_to_step, fmt
from cpms_common.symbols import base_of, binance_to_product, to_binance, to_product
from cpms_common.timeutil import iso, parse_iso


def test_decimal_helpers():
    assert floor_to_step(D("0.123456"), D("0.0001")) == D("0.1234")
    assert fmt(D("10.500")) == "10.5"
    assert fmt(D("1E+2")) == "100"
    assert D(0.1) == Decimal("0.1")


def test_symbols():
    assert to_binance("eth") == "ETHUSDC"
    assert to_product("BTC") == "BTC-USDC"
    assert base_of("SOLUSDC") == "SOL"
    assert base_of("ETH-USDC") == "ETH"
    assert base_of("ETH") == "ETH"
    assert binance_to_product("BTCUSDC") == "BTC-USDC"


def test_time():
    t = parse_iso("2026-12-09T08:15:00Z")
    assert iso(t) == "2026-12-09T08:15:00Z"
    assert iso(parse_iso("2026-12-09")) == "2026-12-09T00:00:00Z"
    assert iso(parse_iso("2026-12-09 10:30:00")) == "2026-12-09T10:30:00Z"
