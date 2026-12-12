"""Einheiten von Volatilitaet, Anfangsstop und Risikoeinheit R mit plausiblen Zahlen.

Hintergrund (Fehler in v0.1.0): r_unit enthielt das Gesamtrisiko der Position in USDC statt des Risikos
je Stueck, und sigma_bar enthielt die 12-h-Bewegung S statt der Volatilitaet je 1-Minuten-Bar.
Ein BTC-Trade bei 48.000 USDC zeigte dadurch r_unit = 10 (richtig: rund 1.100 USDC je BTC),
ein SOL-Trade bei 140 USDC r_unit = 21, was wie ein Stopabstand von 15 % aussah (richtig: rund 4,5 %).
"""
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from cpms.params import RiskParams
from cpms.risk.market import compute_vol, sigma_per_bar
from cpms.risk.sizing import SizeInput, d_init, order_size
from cpms.stops import engine as st

P = RiskParams()
T0 = datetime(2026, 11, 1, tzinfo=UTC)


def _closes(sigma_h: float, hours: int, start: float = 100.0):
    """Abwechselnd +sigma/-sigma Log-Rendite je Stunde: Standardabweichung je Stunde = sigma_h."""
    out, lp = [], D(start).ln()
    for i in range(hours):
        out.append((T0 + timedelta(hours=i), lp.exp()))
        lp += D(str(sigma_h)) * (1 if i % 2 == 0 else -1)
    return out


def test_vol_scaling_hour_to_12h_and_minute():
    v = compute_vol(_closes(0.01, (P.vol_seed_days + P.vol_ref_days + 2) * 24), P)
    assert abs(v.sigma_h - D("0.01")) < D("0.0002")
    # S = sigma_h * sqrt(12): typische Bewegung ueber 12 h, rund 3,46 %
    assert abs(v.S - D("0.03464")) < D("0.0007")
    # je 1-Minuten-Bar: sigma_h / sqrt(60), rund 0,129 % - NICHT S und NICHT sigma_h
    assert abs(v.sigma_bar - D("0.001291")) < D("0.00003")
    assert abs(sigma_per_bar(v.S, P) - v.sigma_bar) < D("0.0000001")


def test_vol_from_minute_like_noise_is_not_scaled_twice():
    # BTC in ruhigem Markt: 0,5 % je Stunde -> S rund 1,7 %, sigma je Minute rund 0,065 %
    v = compute_vol(_closes(0.005, 40 * 24, 48000), P)
    assert D("0.015") < v.S < D("0.02")
    assert D("0.0006") < v.sigma_bar < D("0.0007")


def test_initial_stop_and_r_unit_btc_at_48000():
    S, T, E = D("0.018"), D("0.3"), D(48000)
    d = d_init(S, T, P)                                  # 1,2 x 1,06 x 1,8 % = 2,29 %
    assert abs(d - D("0.022896")) < D("0.000001")
    stop = st.initial_stop(E, S, T, P)
    r_unit = E - stop                                    # USDC je BTC
    assert D(1000) < r_unit < D(1200)
    size = order_size(SizeInput(equity=D(5000), T=T, S=S, usdc_free=D(5000), usdc_in_flight=D(0),
                                asset_value=D(0), total_exposure=D(0), open_risk=D(0)), P)
    qty = size.size / E
    r_usdc = qty * r_unit                                # Gesamtrisiko der Position in USDC
    assert D(12) < r_usdc <= D(25)                       # <= 0,5 % von 5.000 USDC
    assert r_unit / r_usdc > 50                          # die beiden Groessen sind nicht verwechselbar


def test_initial_stop_sol_within_bounds():
    E = D(140)
    for S in (D("0.028"), D("0.035"), D("0.045")):       # SOL: S 2,8 bis 4,5 %
        for T in (D("-0.5"), D("0"), D("0.6")):
            dist = (E - st.initial_stop(E, S, T, P)) / E
            assert P.d_min <= dist <= P.d_max, (S, T, dist)
    # typischer Fall: S 3,5 %, T 0,3 -> 4,45 %, Stop bei rund 133,77
    stop = st.initial_stop(E, D("0.035"), D("0.3"), P)
    assert abs(stop - D("133.77")) < D("0.01")
    # selbst extreme Vola ergibt hoechstens 8 %, nie 15 %
    assert (E - st.initial_stop(E, D("0.20"), D("1"), P)) / E == P.d_max


# --- Nachkauf und Exit-Grund (Retro 10./11.12.: BTC mit 4 Nachkaeufen, Verlust 41 USDC = rund 4 R) ---

def _size(**kw):
    base = dict(equity=D(5000), T=D("-0.3"), S=D("0.0316"), usdc_free=D(4000), usdc_in_flight=D(0),
                asset_value=D(0), total_exposure=D(0), open_risk=D(0))
    base.update(kw)
    return order_size(SizeInput(**base), P)


def test_topup_shares_risk_budget_of_asset():
    from cpms.portfolio import position_risk
    first = _size()
    assert first.reason is None and D(250) < first.size < D(300)          # wie in der Retro: 279,70 USDC
    E = D("48479")
    stop = st.initial_stop(E, D("0.0316"), D("-0.3"), P)
    qty = first.size / E
    risk = position_risk(qty, E, stop, P)
    assert D(10) < risk < D(11.5)                                         # = Budget 25 x f_T
    # Nachkauf 1 % tiefer: Stop bleibt, Budget ist verbraucht -> abgelehnt (vorher: weitere 417 USDC)
    ask = D("47896")
    new_stop = st.topup_stop(stop, ask, D("0.0316"), D("-0.3"), P)
    r = _size(asset_value=qty * ask, total_exposure=qty * ask, open_risk=risk, asset_risk=risk,
              stop_distance=max(P.d_min, 1 - new_stop / ask))
    assert r.reason == "RISK_BUDGET" and r.internal == "ASSET_RISK", r
    # Halbe Position vorhanden -> Nachkauf nur bis zum Rest des Budgets
    r = _size(asset_risk=risk / 2)
    assert r.reason is None and r.binding == "ASSET_RISK"
    assert abs(r.size - first.size / 2) < D(1)
    # Stop ueber dem Einstand (Gewinn gesichert): kein Restrisiko, voller Nachkauf erlaubt
    assert position_risk(qty, E, E * D("1.01"), P) == 0


def test_stop_drift_without_gain_keeps_initial_kind():
    E, S0 = D(48479), D("0.0316")
    stop = st.initial_stop(E, S0, D("-0.3"), P)
    state = st.StopState(E, E, stop, "INITIAL")
    # S faellt etwas (stuendlich neu berechnet): Stop steigt minimal, Kurs war nie ueber E
    u = st.update(state, D(48300), D("0.0300"), D("-0.3"), P)
    assert u.raised and u.state.kind == "INITIAL"
    assert st.exit_reason_for(u.state.kind) == "STOP_LOSS"
    # Kurs ueber Einstand -> echtes Nachziehen
    u = st.update(u.state, D(48900), D("0.0300"), D("-0.3"), P)
    assert u.raised and u.state.kind == "TRAILING"
