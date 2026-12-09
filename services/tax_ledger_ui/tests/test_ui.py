from fastapi.testclient import TestClient

from tax_ledger_ui.app import create_app


def test_serves_index_and_assets():
    cl = TestClient(create_app())
    r = cl.get("/")
    assert r.status_code == 200 and "tax_ledger" in r.text and 'src="static/app.js"' in r.text
    assert cl.get("/static/app.js").status_code == 200
