"""JSON-Ausgabe der CPMS-API: nie inf/nan (Starlette bricht sonst mit 500 ab), Dezimalzahlen als Strings."""
import json
import math
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from cpms.api.app import create_app, finite_json, jsonable_params
from cpms.params import RiskParams, from_dict
from cpms.settings import Settings
from cpms_common.db import make_engine
from cpms_common.testing import quotes_engine


def test_finite_json_replaces_non_finite_floats():
    data = {"a": math.inf, "b": [1.5, -math.inf, {"c": math.nan}], "d": (2, "x"), "e": None}
    assert finite_json(data) == {"a": None, "b": [1.5, None, {"c": None}], "d": [2, "x"], "e": None}


def test_jsonable_params_is_json_compliant_and_roundtrips():
    p = RiskParams()
    out = jsonable_params(p)
    json.dumps(out, allow_nan=False)                     # wirft bei inf/nan
    assert out["k_steps"][-1] == ["Infinity", "0.5"]     # Stufe ohne Obergrenze
    assert out["r_base"] == "0.005" and out["trend_windows_h"] == [12, 48, 168]
    assert out["trend_weights"] == ["0.45", "0.35", "0.2"]
    # Sicherung aus /v1/config laesst sich wieder einlesen
    assert from_dict(out).k_steps == p.k_steps
    assert from_dict(out).k_of_g(Decimal(5)) == Decimal("0.5")


@pytest.mark.db
def test_config_endpoint_200(make_db):
    eng = make_engine(make_db("cpms"))
    qe = quotes_engine(make_db("quotes"))
    s = Settings(db_url="", quotes_db_url="", tax_ledger_url=None)
    r = TestClient(create_app(s, engine=eng, quotes_engine=qe)).get("/v1/config")
    assert r.status_code == 200
    body = json.loads(r.text, parse_constant=lambda c: pytest.fail(f"nicht JSON-konform: {c}"))
    rp = body["risk_params"]
    assert rp["r_base"] == "0.005"                       # Dashboard liest r_base
    assert rp["k_steps"][-1] == ["Infinity", "0.5"]


@pytest.mark.db
def test_signal_with_infinity_in_metrics_is_400(make_db):
    eng = make_engine(make_db("cpms"))
    qe = quotes_engine(make_db("quotes"))
    s = Settings(db_url="", quotes_db_url="", tax_ledger_url=None)
    cl = TestClient(create_app(s, engine=eng, quotes_engine=qe))
    base = '{"signal_id":"%s","signal_ts":"2026-12-16T10:00:00Z","symbol":"ETH","side":"LONG","metrics":%s}'
    for i, m in enumerate(('{"score":Infinity}', '{"a":[1,NaN]}', '{"x":-Infinity}')):
        r = cl.post("/v1/signals", content=base % (f"bad-{i}", m), headers={"content-type": "application/json"})
        assert r.status_code == 400, r.text
        assert r.json()["error"] == "Schemaverletzung"
    r = cl.post("/v1/signals", content=base % ("ok-1", '{"score":1.5}'), headers={"content-type": "application/json"})
    assert r.status_code == 202
