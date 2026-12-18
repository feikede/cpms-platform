"""Tests fuer das Trendfolge-System TREND mit erzeugten Kursreihen (ohne Datenbank)."""
from __future__ import annotations

import bisect
import math
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from cpms_common.quotes import Quote
from csig.framework import RunContext, SystemConfig, build_system, load_config
from csig.systems.trend_system import (TrendParams, TrendSystem, efficiency_ratio, max_drawdown, r_squared,
                                       sigma_eff)

T0 = datetime(2026, 12, 10, 0, 0, tzinfo=UTC)      # Beginn des Trends
M = timedelta(minutes=1)


class FakeQuotes:
    """Liefert Minutenkurse aus erzeugten Reihen, wie QuoteReader (nur die von TREND genutzten Methoden)."""

    def __init__(self, series: dict[str, list[tuple[datetime, float]]], spread: float = 0.0001):
        self.data = {f"{s}USDC": rows for s, rows in series.items()}
        self.times = {k: [t for t, _ in v] for k, v in self.data.items()}
        self.spread = spread

    def _q(self, sym: str, t: datetime, mid: float) -> Quote:
        h = Decimal(str(mid)) * Decimal(str(self.spread)) / 2
        m = Decimal(str(mid))
        return Quote(sym, t, m - h, m + h, "ticker", t)

    def minutes(self, symbol, start, end, *, source=None):
        ts = self.times[symbol]
        a, b = bisect.bisect_right(ts, start), bisect.bisect_right(ts, end)
        return [self._q(symbol, t, p) for t, p in self.data[symbol][a:b]]

    def hourly_closes(self, symbol, end, hours):
        end_hour = end.replace(minute=0, second=0, microsecond=0)
        start = end_hour - timedelta(hours=hours)
        ts = self.times[symbol]
        out = []
        h = start
        while h < end_hour:
            k = bisect.bisect_left(ts, h + timedelta(hours=1)) - 1
            if k >= 0 and ts[k] >= h:
                out.append((h, Decimal(str(self.data[symbol][k][1]))))
            h += timedelta(hours=1)
        return out


def make_series(seed: int, sigma_h: float, start_price: float, shape,
                until_h: float = 20) -> list[tuple[datetime, float]]:
    """40 Tage Zufallspfad (Stundenvola sigma_h) bis T0 - 24 h, dann ruhig; ab T0 Log-Abweichung shape(m)."""
    rng = random.Random(seed)
    step = sigma_h / math.sqrt(60)
    rows = []
    t = T0 - timedelta(days=40)
    lp = math.log(start_price)
    quiet_from = T0 - timedelta(hours=24)
    base = None
    while t <= T0 + timedelta(hours=until_h):
        if t < quiet_from:
            lp += rng.gauss(0, step)
            rows.append((t, math.exp(lp)))
        else:
            if base is None:
                base = lp
            m = (t - T0).total_seconds() / 60
            noise = rng.gauss(0, 0.0002)
            rows.append((t, math.exp(base + noise + (shape(m) if m >= 0 else 0.0))))
        t += M
    return rows


def flat(m: float) -> float:
    return 0.0


def stable_trend(m: float) -> float:
    return 0.026 / 360 * m + 0.002 * math.sin(2 * math.pi * m / 60)


def run(system: TrendSystem, quotes: FakeQuotes, instruments: list[str], start: datetime, end: datetime):
    sent = []
    t = start
    while t <= end:
        for s in system.evaluate(RunContext(t, quotes), instruments):
            sent.append((t, s))
        t += M
    return sent


def scenario(eth_shape, btc_shape=flat, until_h: float = 20) -> FakeQuotes:
    return FakeQuotes({"ETH": make_series(1, 0.008, 3000, eth_shape, until_h),
                       "BTC": make_series(2, 0.005, 90000, btc_shape, until_h)})


def test_stable_trend_gives_exactly_one_signal():
    q = scenario(stable_trend)
    sent = run(TrendSystem("trend_pb"), q, ["ETH"], T0, T0 + timedelta(hours=14))
    assert len(sent) == 1
    ts, sig = sent[0]
    assert sig.symbol == "ETH" and sig.side == "LONG" and sig.notes == "TREND pullback"
    assert T0 + timedelta(hours=2) < ts < T0 + timedelta(hours=8)
    for k in ("z6", "r2", "er", "dist_ema24_sigma", "sigma_h", "btc_r6_pct"):
        assert isinstance(sig.metrics[k], float) and math.isfinite(sig.metrics[k])
    assert 0.8 <= sig.metrics["z6"] <= 2.5 and sig.metrics["r2"] >= 0.6


def test_restart_rebuilds_lock_and_does_not_repeat():
    q = scenario(stable_trend)
    sent = run(TrendSystem("trend_pb"), q, ["ETH"], T0, T0 + timedelta(hours=14))
    ts = sent[0][0]
    again = TrendSystem("trend_pb")                    # Neustart von CSIG 30 min nach dem Signal
    assert run(again, q, ["ETH"], ts + 30 * M, ts + timedelta(hours=3)) == []
    assert "ETH" in again.locks


def test_signal_during_replay_is_not_sent():
    q = scenario(stable_trend)
    ts = run(TrendSystem("trend_pb"), q, ["ETH"], T0, T0 + timedelta(hours=14))[0][0]
    fresh = TrendSystem("trend_pb")
    assert fresh.evaluate(RunContext(ts + M, q), ["ETH"]) == []


def test_sideways_gives_no_signal():
    q = scenario(lambda m: 0.004 * math.sin(2 * math.pi * m / 90))
    assert run(TrendSystem(), q, ["ETH"], T0, T0 + timedelta(hours=14)) == []


def test_choppy_rise_gives_no_signal():
    # gleiche Nettobewegung, aber grosse Schwuenge: R^2, ER und Ruecksetzer schlagen an
    q = scenario(lambda m: 0.026 / 360 * m + 0.012 * math.sin(2 * math.pi * m / 100))
    assert run(TrendSystem(), q, ["ETH"], T0, T0 + timedelta(hours=14)) == []


def test_steep_rise_is_overextended():
    q = scenario(lambda m: 0.09 / 360 * m + 0.002 * math.sin(2 * math.pi * m / 60))
    assert run(TrendSystem(), q, ["ETH"], T0, T0 + timedelta(hours=14)) == []


def test_falling_btc_blocks_signal():
    q = scenario(stable_trend, btc_shape=lambda m: -0.02 / 360 * m)
    assert run(TrendSystem(), q, ["ETH"], T0, T0 + timedelta(hours=14)) == []


def test_new_trend_after_lock_gives_second_signal():
    def two_trends(m: float) -> float:
        # Trend 10 h, Ruecklauf 4 h, ruhig bis 18 h, dann zweiter Trend
        up = 0.026 / 360
        wig = 0.002 * math.sin(2 * math.pi * m / 60)
        if m < 600:
            return up * m + wig
        if m < 840:
            return up * 600 - 0.03 * (m - 600) / 240 + wig
        top = up * 600 - 0.03
        if m < 1080:
            return top + wig
        return top + up * (m - 1080) + wig

    q = scenario(two_trends, until_h=30)
    sent = run(TrendSystem(), q, ["ETH"], T0, T0 + timedelta(hours=30))
    assert len(sent) == 2
    assert sent[1][0] - sent[0][0] >= timedelta(hours=8)


def test_stale_quotes_give_no_signal():
    q = scenario(stable_trend)
    ts = run(TrendSystem(), q, ["ETH"], T0, T0 + timedelta(hours=14))[0][0]
    # gleiche Daten, aber der Lauf kommt 10 min nach dem letzten Kurs: kein Signal
    sysx = TrendSystem()
    sysx.evaluate(RunContext(ts - 60 * M, q), ["ETH"])
    cut = FakeQuotes({k[:-4]: [r for r in v if r[0] <= ts] for k, v in q.data.items()})
    assert sysx.evaluate(RunContext(ts + 10 * M, cut), ["ETH"]) == []


def test_breakout_mode_signals_earlier_or_equal():
    q = scenario(stable_trend)
    pb = run(TrendSystem(), q, ["ETH"], T0, T0 + timedelta(hours=14))
    bo = run(TrendSystem(entry="breakout"), q, ["ETH"], T0, T0 + timedelta(hours=14))
    assert len(bo) == 1 and bo[0][1].notes == "TREND breakout" and bo[0][0] <= pb[0][0]


def test_indicator_helpers():
    assert r_squared([0, 1, 2, 3, 4]) == pytest.approx(1.0)
    assert r_squared([1, 1, 1]) == 0.0
    assert efficiency_ratio([1, 2, 3]) == pytest.approx(1.0)
    assert efficiency_ratio([1, 2, 1]) == 0.0
    assert max_drawdown([100, 110, 99, 120]) == pytest.approx(math.log(110 / 99))
    hours = [(T0 + timedelta(hours=i), Decimal(100 + (i % 2))) for i in range(24 * 40)]
    s = sigma_eff(hours, TrendParams())
    assert s == pytest.approx(math.log(101 / 100), rel=0.05)
    assert sigma_eff(hours[:10], TrendParams()) is None


def test_params_validation():
    with pytest.raises(ValueError):
        TrendParams(entry="dip")
    with pytest.raises(ValueError):
        TrendParams(ema_h=[4, 1, 12])
    with pytest.raises(TypeError):
        TrendSystem(unbekannt=1)


def test_build_from_config(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("systems:\n"
                 "  - {basket_id: TREND, name: trend_pb, kind: trend, instruments: [eth, sol],"
                 " params: {entry: pullback, ema_h: [1, 4, 12], z_min: 0.9}}\n")
    cfg = load_config(str(p))[0]
    system = build_system(cfg)
    assert isinstance(system, TrendSystem) and system.name == "trend_pb" and system.p.z_min == 0.9
    assert cfg.basket_id == "TREND"


def test_shipped_csig_yaml_builds():
    import pathlib
    path = pathlib.Path(__file__).resolve().parents[1] / "csig.yaml"
    cfgs = {c.name: c for c in load_config(str(path))}
    assert cfgs["trend_pb"].kind == "trend"
    assert isinstance(build_system(cfgs["trend_pb"]), TrendSystem)
    assert isinstance(build_system(SystemConfig("x", "trend")), TrendSystem)


@pytest.mark.db
def test_with_real_quote_reader(make_db):
    """Gleicher Ablauf gegen die echte Kurs-DB (Decimal-Kurse, hourly_closes per SQL)."""
    from cpms_common.quotes import QuoteReader
    from cpms_common.testing import put_quotes_bulk, quotes_engine

    fake = scenario(stable_trend, until_h=8)
    qe = quotes_engine(make_db("quotes"))
    rows = []
    for sym, data in fake.data.items():
        for t, p in data:
            if t >= T0 - timedelta(days=38):
                q = fake._q(sym, t, p)
                rows.append((sym, t, q.bid, q.ask, "ticker"))
    put_quotes_bulk(qe, rows)
    reader = QuoteReader(qe)
    want = run(TrendSystem(), fake, ["ETH"], T0 + timedelta(hours=1), T0 + timedelta(hours=8))
    got = run(TrendSystem(), reader, ["ETH"], T0 + timedelta(hours=1), T0 + timedelta(hours=8))
    assert len(got) == len(want) == 1
    assert got[0][0] == want[0][0]
