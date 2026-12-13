from datetime import UTC, datetime, timedelta

import httpx

from cpms_common.quotes import QuoteReader
from cpms_common.testing import put_quote, quotes_engine
from csig.framework import Runner, SystemConfig, load_config, signal_id
from csig.systems.random_system import RandomSystem

NOW = datetime(2026, 12, 9, 8, 15, 5, tzinfo=UTC)


def test_random_sends_deterministic_ids_and_skips_stale(make_db, tmp_path):
    qe = quotes_engine(make_db("quotes"))
    put_quote(qe, "ETHUSDC", NOW.replace(second=0), 3000, fetched_at=NOW)
    put_quote(qe, "SOLUSDC", NOW.replace(second=0) - timedelta(hours=1), 150)   # veraltet
    sent = []

    def handler(req: httpx.Request):
        import json
        sent.append(json.loads(req.content))
        return httpx.Response(202, json={"status": "PENDING"})

    cfg = SystemConfig(name="RANDOM", kind="random", instruments=["ETH", "SOL", "BTC"])
    runner = Runner([(cfg, RandomSystem("RANDOM", p=1.0, seed=1))], QuoteReader(qe),
                    httpx.Client(base_url="http://cpms", transport=httpx.MockTransport(handler)), clock=lambda: NOW)
    res = runner.run_once()
    assert [r["signal"]["symbol"] for r in res] == ["ETH"]
    assert sent[0]["signal_id"] == signal_id("RANDOM", "ETH", NOW.replace(second=0)) == "RANDOM-ETH-20261209T0815Z"
    assert sent[0]["signal_ts"] == "2026-12-09T08:15:00Z" and sent[0]["strategy"] == "RANDOM"
    assert runner.run_once() == []          # Intervall noch nicht erreicht


def test_failing_system_does_not_stop_others(make_db):
    qe = quotes_engine(make_db("quotes"))
    put_quote(qe, "ETHUSDC", NOW.replace(second=0), 3000, fetched_at=NOW)

    class Boom:
        name = "BOOM"

        def evaluate(self, ctx, instruments):
            raise RuntimeError("kaputt")

    cl = httpx.Client(base_url="http://x", transport=httpx.MockTransport(lambda r: httpx.Response(202, json={})))
    runner = Runner([(SystemConfig("BOOM", "boom"), Boom()),
                     (SystemConfig("RANDOM", "random", instruments=["ETH"]), RandomSystem(p=1.0, seed=2))],
                    QuoteReader(qe), cl, clock=lambda: NOW)
    assert len(runner.run_once()) == 1


def test_probability_default():
    r = RandomSystem()
    assert abs(r.p - 2 / 1440) < 1e-12


def test_load_config(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("systems:\n  - name: RANDOM\n    instruments: [eth]\n    params: {p: 0.5, seed: 3}\n")
    cfg = load_config(str(p))
    assert cfg[0].instruments == ["ETH"] and cfg[0].interval_sec == 60 and cfg[0].params["p"] == 0.5


def test_basket_id_from_config_and_sent(make_db, tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("systems:\n"
                 "  - {basket_id: RANDOM, name: random60, kind: random, interval_sec: 60, instruments: [eth]}\n"
                 "  - {basket_id: RANDOM, name: random120, kind: random, interval_sec: 120, instruments: [eth]}\n"
                 "  - {name: SOLO, kind: random, instruments: [eth]}\n")
    cfgs = load_config(str(p))
    assert [(c.basket_id, c.name) for c in cfgs] == [("RANDOM", "random60"), ("RANDOM", "random120"), ("SOLO", "SOLO")]

    qe = quotes_engine(make_db("quotes"))
    put_quote(qe, "ETHUSDC", NOW.replace(second=0), 3000, fetched_at=NOW)
    sent = []

    def handler(req: httpx.Request):
        import json
        sent.append(json.loads(req.content))
        return httpx.Response(202, json={"status": "PENDING"})

    runner = Runner([(c, RandomSystem(c.name, p=1.0, seed=1)) for c in cfgs], QuoteReader(qe),
                    httpx.Client(base_url="http://cpms", transport=httpx.MockTransport(handler)), clock=lambda: NOW)
    runner.run_once()
    assert sorted((b["basket_id"], b["strategy"], b["signal_id"]) for b in sent) == [
        ("RANDOM", "random120", "random120-ETH-20261209T0815Z"),
        ("RANDOM", "random60", "random60-ETH-20261209T0815Z"),
        ("SOLO", "SOLO", "SOLO-ETH-20261209T0815Z")]


def test_duplicate_system_name_rejected(tmp_path):
    import pytest
    p = tmp_path / "c.yaml"
    p.write_text("systems:\n  - {name: random60, kind: random}\n  - {basket_id: X, name: random60, kind: random}\n")
    with pytest.raises(ValueError, match="random60"):
        load_config(str(p))
