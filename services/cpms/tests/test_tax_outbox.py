"""Feste Regel: MOCK-Fills gehen nie an tax_ledger. LIVE-Fills landen idempotent im Postausgang."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from cpms import repo
from cpms.execution.orders import OrderManager
from cpms.outbox.dispatch import dispatch
from cpms_common.db import make_engine
from cpms_common.migrate import apply_migrations, find_migrations_dir

pytestmark = pytest.mark.db
TS = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def eng(make_db):
    e = make_engine(make_db("cpms"))
    apply_migrations(e, find_migrations_dir(__file__))
    return e


def _enqueue(eng, mode, trade_id):
    fake = SimpleNamespace(s=SimpleNamespace(exchange="binance", account_id="binance-main"))
    o = SimpleNamespace(exchange_order_id="1", client_order_id="c-1", symbol="ETH", side="BUY")
    with eng.begin() as c:
        repo.kv_set(c, "cexe_mode", mode)
        OrderManager._enqueue_tax(fake, c, o, {"exchange_trade_id": trade_id, "ts_source": "EXCHANGE"}, TS,
                                  Decimal("0.1"), Decimal("3000"), Decimal("300"), Decimal("0.0005"), "BNB")
    with eng.connect() as c:
        return c.execute(text("SELECT count(*) FROM outbox")).scalar()


def test_mock_mode_never_enqueues(eng):
    assert _enqueue(eng, "MOCK", "123") == 0


def test_mock_trade_id_never_enqueued_even_in_live(eng):
    assert _enqueue(eng, "LIVE", "MOCK-7") == 0


def test_db_constraint_blocks_mock(eng):
    with pytest.raises(IntegrityError), eng.begin() as c:
        c.execute(text("INSERT INTO outbox(kind, dedupe_key, payload) VALUES ('TRADE_EXECUTION','binance:MOCK-1','{}')"))


def test_live_enqueue_idempotent_and_dispatch(eng):
    assert _enqueue(eng, "LIVE", "555") == 1
    assert _enqueue(eng, "LIVE", "555") == 1
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(201, json={})

    http = httpx.Client(base_url="http://tax", transport=httpx.MockTransport(handler))
    cexe = SimpleNamespace(raw=lambda coid: SimpleNamespace(status_code=404, body={}))
    # Outbox-Eintraege sind ab DB-now() faellig: mit der echten Uhr versenden, nicht mit dem festen TS
    now = datetime.now(timezone.utc) + timedelta(seconds=1)
    assert dispatch(eng, http, cexe, now) == 1
    assert len(seen) == 1 and b'"trade_id":"555"' in seen[0].content.replace(b" ", b"")
    assert dispatch(eng, http, cexe, now) == 0
