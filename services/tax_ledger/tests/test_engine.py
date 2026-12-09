"""Abnahmekriterien aus docs/tax_ledger_req.md als Tests der reinen Engine (eigene Testdaten, nie MOCK-Fills)."""
from datetime import UTC, datetime
from decimal import Decimal as D

from tax_ledger.engine import Execution, Movement, compute, is_within_holding_period


def ex(i, at, side, base, quote, bq, qq, gross, fee_asset=None, fq="0", fee_eur="0", account="binance"):
    return Execution(f"e{i}", f"t{i}", at, account, side, base, quote, D(bq), D(qq), fee_asset, D(fq), D(gross),
                     D(fee_eur))


def t(day, month=10, year=2026, hour=12):
    return datetime(year, month, day, hour, tzinfo=UTC)


def test_fifo_example_section_6():
    """AT-01, AT-06, AT-07: Lot A 0,01 BTC fuer 800, Lot B 0,02 fuer 1.700, Verkauf 0,015 fuer 1.350 (Gebuehr 0,50)."""
    r = compute([ex(1, t(1), "BUY", "BTC", "EUR", "0.01", "800", "800"),
                 ex(2, t(2), "BUY", "BTC", "EUR", "0.02", "1700", "1700"),
                 ex(3, t(3), "SELL", "BTC", "EUR", "0.015", "1350", "1350", "EUR", "0.50", "0.50")], [])
    gain = sum(d.realized_pnl_eur for d in r.disposals)
    assert gain == D("124.50")
    assert len(r.disposals) == 2                      # zwei Lots anteilig aufgeloest
    lot_b = [lot for lot in r.lots if lot.asset == "BTC" and lot.remaining_quantity > 0]
    assert len(lot_b) == 1 and lot_b[0].remaining_quantity == D("0.015") and lot_b[0].remaining_cost_eur == D("1275")


def test_usdc_example_section_7():
    """AT-02, AT-03: USDC-Gewinn allein aus EUR-Kursaenderung."""
    r = compute([ex(1, t(1), "BUY", "USDC", "EUR", "1000", "920", "920"),
                 ex(2, t(2), "BUY", "BTC", "USDC", "0.01", "1000", "940"),
                 ex(3, t(3), "SELL", "BTC", "USDC", "0.01", "1100", "1023")], [])
    by = {}
    for d in r.disposals:
        by[d.asset] = by.get(d.asset, D(0)) + d.realized_pnl_eur
    assert by == {"USDC": D("20"), "BTC": D("83")}
    usdc = [lot for lot in r.lots if lot.asset == "USDC" and lot.remaining_quantity > 0]
    assert usdc[0].remaining_quantity == D("1100") and usdc[0].remaining_cost_eur == D("1023")


def test_bnb_fee_section_8():
    """AT-04: Gebuehr 0,001 BNB (Kosten 0,50, Wert 0,65) -> BNB-Gewinn 0,15, Handelsgebuehr 0,65 im Einstand."""
    r = compute([ex(2, t(2), "BUY", "BTC", "EUR", "0.01", "800", "800", "BNB", "0.001", "0.65")],
                [Movement("m1", "CRYPTO_DEPOSIT", "BNB", D("0.001"), t(1), "binance", value_eur=D("0.50"))])
    bnb = [d for d in r.disposals if d.asset == "BNB"]
    assert bnb[0].realized_pnl_eur == D("0.15") and bnb[0].kind == "FEE"
    btc = [lot for lot in r.lots if lot.asset == "BTC"][0]
    assert btc.acquisition_cost_eur == D("800.65")


def test_fee_in_base_asset():
    """AT-05: Gebuehr im Base-Asset reduziert die Menge, Kosten bleiben der Bruttowert."""
    r = compute([ex(1, t(1), "BUY", "ETH", "EUR", "1", "3000", "3000", "ETH", "0.001", "3")], [])
    lot = r.lots[0]
    assert lot.original_quantity == D("0.999") and lot.acquisition_cost_eur == D("3000")


def test_internal_transfer_and_network_fee():
    """AT-08, AT-09: Transfer ohne Realisierung, Netzwerkgebuehr als eigene Veraeusserung."""
    r = compute([ex(1, t(1), "BUY", "BTC", "EUR", "0.1", "8000", "8000", account="coinbase")],
                [Movement("m1", "INTERNAL_TRANSFER", "BTC", D("0.0999"), t(2), "coinbase", destination="binance"),
                 Movement("m2", "NETWORK_FEE", "BTC", D("0.0001"), t(2, hour=13), "coinbase", value_eur=D("9"))])
    assert [d.kind for d in r.disposals] == ["NETWORK_FEE"]
    moved = [lot for lot in r.lots if lot.account_id == "binance"][0]
    assert moved.acquired_at == t(1) and moved.remaining_cost_eur == D("7992")


def test_holding_period_calendar():
    """AT-10, AT-11: Verkauf am Jahrestag noch steuerpflichtig, am Tag danach steuerfrei."""
    acq = datetime(2025, 3, 10, 10, tzinfo=UTC)
    assert is_within_holding_period(acq, datetime(2026, 3, 10, 12, tzinfo=UTC))
    assert not is_within_holding_period(acq, datetime(2026, 3, 11, 12, tzinfo=UTC))
    # Zeitzone: 23:30 UTC am 10.03. ist in Berlin schon der 11.03.
    assert not is_within_holding_period(acq, datetime(2026, 3, 10, 23, 30, tzinfo=UTC))
    r = compute([ex(1, datetime(2025, 3, 10, 10, tzinfo=UTC), "BUY", "BTC", "EUR", "1", "50000", "50000"),
                 ex(2, datetime(2026, 3, 11, 10, tzinfo=UTC), "SELL", "BTC", "EUR", "1", "60000", "60000")], [])
    assert r.disposals[0].tax_relevant is False and r.disposals[0].holding_period_days == 366


def test_year_boundary_and_missing_cost():
    """AT-12, AT-16, AT-17: Steuerjahr nach deutscher Ortszeit; fehlende Anschaffungskosten werden markiert."""
    r = compute([ex(1, datetime(2026, 12, 31, 23, 30, tzinfo=UTC), "SELL", "ETH", "EUR", "1", "3000", "3000")], [])
    d = r.disposals[0]
    assert d.tax_year == 2027 and d.warning == "Anschaffungskosten fehlen"
    assert any("Negativer rechnerischer Bestand" in w for w in r.warnings)


def test_partial_fills_and_determinism():
    """AT-13, AT-18: mehrere Partial Fills; Neuberechnung liefert identisches Ergebnis."""
    execs = [ex(i, t(1, hour=10 + i), "BUY", "SOL", "EUR", "1", "150", "150") for i in range(3)]
    execs.append(ex(9, t(5), "SELL", "SOL", "EUR", "2.5", "400", "400"))
    r1, r2 = compute(execs, []), compute(list(reversed(execs)), [])
    assert r1.digest() == r2.digest()
    assert sum(d.quantity for d in r1.disposals) == D("2.5")
