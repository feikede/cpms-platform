"""Rechenbeispiele aus dem Risikokonzept als Tests."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from cpms.params import RiskParams, from_dict
from cpms.risk.checks import LongContext, SignalView, evaluate_long
from cpms.risk.gate import GateInput, check_bull_trap
from cpms.risk.market import compute_trend, compute_vol, missing_hours, risk_off_triggered
from cpms.risk.sizing import SizeInput, d_init, f_T, order_size, total_exposure_cap
from cpms.stops import engine as st

P = RiskParams()
S_ETH = D("0.0277")


def test_trend_factor_table():
    assert f_T(D("-0.6"), P) == 0
    assert f_T(D("-0.59"), P) == D("0.25")
    assert f_T(D("0"), P) == D("0.6")
    assert f_T(D("0.3"), P) == D("0.78")
    assert f_T(D("0.7"), P) == 1


def test_order_size_examples_eth():
    expected = {D("0.4"): 540, D("0"): 414, D("-0.5"): 228}
    for T, G in expected.items():
        r = order_size(SizeInput(equity=D(5000), T=T, S=S_ETH, usdc_free=D(5000), usdc_in_flight=D(0),
                                 asset_value=D(0), total_exposure=D(0), open_risk=D(0)), P)
        assert r.reason is None
        assert abs(r.size - G) <= 1, (T, r)
    r = order_size(SizeInput(D(5000), D("-0.7"), S_ETH, D(5000), D(0), D(0), D(0), D(0)), P)
    assert r.reason == "BELOW_MIN_ORDER"


def test_limits_asset_cap_and_usdc():
    base = dict(equity=D(5000), T=D("0.4"), S=S_ETH, usdc_in_flight=D(0), total_exposure=D(0), open_risk=D(0))
    r = order_size(SizeInput(usdc_free=D(5000), asset_value=D(1500), **base), P)
    assert r.reason == "WEIGHT_CAP" and r.internal == "ASSET_LIMIT"
    r = order_size(SizeInput(usdc_free=D(100), asset_value=D(0), **base), P)
    assert r.binding == "USDC" and r.size == D("50.00")
    r = order_size(SizeInput(usdc_free=D(55), asset_value=D(0), **base), P)
    assert r.reason == "INSUFFICIENT_USDC"
    assert total_exposure_cap(D(-1), P) == D("0.30") and total_exposure_cap(D(1), P) == D("0.80")


def test_stop_example_eth():
    T = D("0.4")
    E = D(3000)
    s0 = st.initial_stop(E, S_ETH, T, P)
    assert abs(s0 - D("2892")) < 1
    state = st.StopState(E, E, s0, "INITIAL")
    u = st.update(state, D(3060), S_ETH, T, P)
    assert u.raised and u.state.kind == "TRAILING" and u.state.stop == D(3030)   # Gewinnsicherung
    u = st.update(u.state, D(3120), S_ETH, T, P)
    assert u.state.stop == D(3060) and u.state.kind == "TRAILING"
    u = st.update(u.state, D(3100), S_ETH, D("-0.5"), P)
    assert abs(u.state.stop - D("3065")) < 1
    # Stop sinkt nie
    u2 = st.update(u.state, D(3070), S_ETH, D("0.9"), P)
    assert u2.state.stop >= u.state.stop and not u2.raised
    assert st.triggered(D(3060), u.state.stop)
    assert st.exit_reason_for("INITIAL") == "STOP_LOSS"


def test_stop_example_eth_without_profit_lock():
    p = from_dict({"profit_lock_at": "0"})
    state = st.StopState(D(3000), D(3000), D(2892), "INITIAL")
    u = st.update(state, D(3060), S_ETH, D("0.4"), p)
    assert u.state.kind == "BREAKEVEN" and abs(u.state.stop - D("3007.5")) < D("0.01")
    u = st.update(u.state, D(3120), S_ETH, D("0.4"), p)
    assert abs(u.state.stop - D("3055")) < 1 and u.state.kind == "TRAILING"


def test_profit_lock():
    E = D(100)
    state = st.StopState(E, E, D(96), "INITIAL")
    assert st.profit_lock_price(E, D("100.99"), P) is None
    u = st.update(state, D(101), D("0.05"), D(0), P)               # genau +1 %, g < 0,5: nur Sicherung greift
    assert u.state.stop == D("100.5") and u.state.kind == "TRAILING"
    u = st.update(u.state, D("102.5"), D("0.05"), D(0), P)
    assert u.state.stop == D("101.25")                             # Haelfte von +2,5 %
    u = st.update(u.state, D("101.5"), D("0.05"), D(0), P)
    assert u.state.stop == D("101.25") and not u.raised            # sinkt nie
    assert st.triggered(D("101.25"), u.state.stop) and st.exit_reason_for(u.state.kind) == "TRAILING_STOP"


def test_risk_off_pulls_stop_close():
    state = st.StopState(D(100), D("100.8"), D(97), "INITIAL")     # unter +1 %: nur RISK_OFF wirkt
    u = st.update(state, D(100.5), D("0.03"), D(0), P, risk_off=True)
    assert abs(u.state.stop - D("100.5") * (1 - D("0.4") * D("0.03"))) < D("0.0001")


def test_time_stops():
    t0 = datetime(2026, 12, 9, tzinfo=UTC)
    assert not st.time_stop_due(t0, t0 + timedelta(hours=17), D(0), P)
    assert st.time_stop_due(t0, t0 + timedelta(hours=18), D("0.4"), P)
    assert not st.time_stop_due(t0, t0 + timedelta(hours=20), D("0.6"), P)
    assert st.time_stop_due(t0, t0 + timedelta(hours=36), D("3"), P)


def test_topup_stop_never_falls():
    assert st.topup_stop(D(3008), D(3060), S_ETH, D("0.4"), P) == D(3008)


def _series(n_hours, start_price, drift_per_h, end):
    out = []
    p = D(start_price)
    for i in range(n_hours, 0, -1):
        # leichte Schwingung fuer Volatilitaet
        osc = D("0.004") if i % 2 else D("-0.004")
        p = p * (1 + D(drift_per_h) + osc)
        out.append((end.replace(minute=0) - timedelta(hours=i), p))
    return out


def test_trend_and_vol():
    end = datetime(2026, 12, 9, 8, 30, tzinfo=UTC)
    up = _series(24 * 40, 90000, "0.0005", end)
    vol = compute_vol(up, P)
    assert vol and D("0.003") < vol.sigma_h < D("0.006")
    T = compute_trend(up, vol.sigma_h, end, P)
    assert T is not None and T > D("0.3")
    down = _series(24 * 40, 90000, "-0.0008", end)
    vd = compute_vol(down, P)
    Td = compute_trend(down, vd.sigma_h, end, P)
    assert Td < D("-0.3")
    # Luecken: mehr als 2 fehlende Stunden in 24 h -> unbekannt
    gappy = [x for x in up if not (end - timedelta(hours=6) <= x[0] < end - timedelta(hours=2))]
    assert missing_hours(gappy, end) == 4
    assert compute_trend(gappy, vol.sigma_h, end, P) is None


def test_risk_off_conditions():
    assert risk_off_triggered(D(98), D(100), D(100), D("0.005"), P) == ["BTC_DROP_1H"]
    assert "BTC_BELOW_24H_HIGH" in risk_off_triggered(D(93), D(93.5), D(100), D("0.005"), P)
    assert risk_off_triggered(D(99.5), D(100), D(100), D("0.005"), P) == []


def _gate(**kw):
    base = dict(is_btc=False, mid_now=D(3000), ema24=D(3000), sigma_h=D("0.008"), S=S_ETH, T=D(0),
                high_last_window=D(3000), high_prior=D(3010), coin_change_60m=D(0), btc_change_60m=D(0),
                sigma_btc=D("0.005"), spread_now=D("0.01"), spreads_24h=[D("0.01")] * 10)
    base.update(kw)
    return GateInput(**base)


def test_bull_trap_gate():
    assert check_bull_trap(_gate(), P) is None
    r = check_bull_trap(_gate(mid_now=D(3250)), P)
    assert r.sub_reason == "OVEREXTENDED" and r.external_reason == "LOW_CONVICTION"
    r = check_bull_trap(_gate(mid_now=D(3070), high_last_window=D(3105), high_prior=D(3100)), P)
    assert r.sub_reason == "FAILED_BREAKOUT"
    r = check_bull_trap(_gate(coin_change_60m=D("0.021")), P)
    assert r.sub_reason == "ISOLATED_SPIKE"
    assert check_bull_trap(_gate(coin_change_60m=D("0.021"), is_btc=True), P) is None
    r = check_bull_trap(_gate(spread_now=D("0.04")), P)
    assert r.sub_reason == "THIN_BOOK" and r.external_reason == "SPREAD_TOO_WIDE"


def _ctx(**kw):
    now = datetime(2026, 12, 9, 8, 0, 30, tzinfo=UTC)
    base = dict(now=now, allowed_symbols={"BTC", "ETH", "SOL"}, risk_state="ACTIVE", cexe_ready=True,
                reconcile_ok=True, product_locked=False, busy=False, last_buy_at=None, open_positions=0,
                has_position=False, bid=D(3000), ask=D("3000.3"), quote_age_s=20.0, T=D("0.2"), S=S_ETH,
                risk_off=False, gate=_gate(),
                size=SizeInput(D(5000), D("0.2"), S_ETH, D(5000), D(0), D(0), D(0), D(0)))
    base.update(kw)
    return LongContext(**base)


def _sig(**kw):
    now = datetime(2026, 12, 9, 8, 0, 0, tzinfo=UTC)
    base = dict(signal_id="s", symbol="ETH", side="LONG", signal_ts=now, received_at=now)
    base.update(kw)
    return SignalView(**base)


def test_check_order():
    assert evaluate_long(_sig(), _ctx(), P).status == "ACCEPTED"
    assert evaluate_long(_sig(symbol="BNB"), _ctx(), P).reason_code == "UNKNOWN_SYMBOL"
    assert evaluate_long(_sig(validation="VETO"), _ctx(), P).reason_code == "VETOED"
    old = datetime(2026, 12, 9, 7, 58, tzinfo=UTC)
    assert evaluate_long(_sig(signal_ts=old), _ctx(), P).reason_code == "STALE_SIGNAL"
    assert evaluate_long(_sig(), _ctx(busy=True), P).reason_code == "POSITION_BUSY"
    assert evaluate_long(_sig(), _ctx(quote_age_s=300.0), P).reason_code == "PRICE_STALE"
    assert evaluate_long(_sig(), _ctx(T=D("-0.7")), P).reason_code == "BTC_TREND_GATE_VETO"
    assert evaluate_long(_sig(), _ctx(T=None), P).reason_code == "BTC_TREND_GATE_UNAVAILABLE"
    assert evaluate_long(_sig(), _ctx(risk_state="PAUSED"), P).reason_code == "RISK_HALT"
    d = evaluate_long(_sig(), _ctx(gate=_gate(mid_now=D(3250))), P)
    assert d.reason_code == "LOW_CONVICTION" and d.internal_reason == "BULL_TRAP:OVEREXTENDED"
    d = evaluate_long(_sig(), _ctx(open_positions=5), P)
    assert d.reason_code == "MAX_POSITIONS"
    assert evaluate_long(_sig(), _ctx(open_positions=5, has_position=True), P).status == "ACCEPTED"


def test_topup_only_with_stop_at_new_breakeven():
    qty, cost = D("0.18"), D("540.405")                             # Einstand 3.002,25
    # +2 %: neuer Break-even liegt mehr als 0,3 % unter dem bid -> erlaubt
    up = dict(has_position=True, bid=D(3060), ask=D("3060.3"), pos_qty=qty, pos_cost=cost, gate=None)
    assert evaluate_long(_sig(), _ctx(**up), P).status == "ACCEPTED"
    # kaum im Plus oder im Minus -> abgelehnt, nach aussen vorhandener ReasonCode
    for bid in (D(3012), D(2950)):
        d = evaluate_long(_sig(), _ctx(**{**up, "bid": bid, "ask": bid + D("0.3")}), P)
        assert (d.status, d.reason_code, d.internal_reason) == ("REJECTED", "RISK_BUDGET", "TOPUP_BREAKEVEN")
        off = from_dict({"topup_require_breakeven": False})
        assert evaluate_long(_sig(), _ctx(**{**up, "bid": bid, "ask": bid + D("0.3")}), off).status == "ACCEPTED"


def test_params_from_dict():
    p = from_dict({"k_init": "1.3", "k_steps": [["0.5", "1.1"], ["Infinity", "0.5"]], "time_stop_soft_h": 20})
    assert p.k_init == D("1.3") and p.k_of_g(D("0.7")) == D("0.5") and p.time_stop_soft_h == 20
    assert d_init(S_ETH, D("0.4"), P) > D("0.035")
