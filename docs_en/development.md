# Development

> English translation of [`docs/entwicklung.md`](../docs/entwicklung.md). The German original is authoritative.

## Setting up PyCharm

1. Open the `cpms-platform` folder as a project, `git init` if there is no repository yet.
2. Interpreter: one shared venv with Python 3.12 in the project (`.venv`) is enough for development:
   ```bash
   python3.12 -m venv .venv && . .venv/bin/activate
   pip install -e libs/common -e services/quotes_job -e services/quotes_api -e services/cexe \
               -e services/csig -e services/cpms -e services/tax_ledger -e services/tax_ledger_ui
   pip install pytest pyyaml
   ```
   Alternatively, without installing: mark the `src` folders of all services and `libs/common/src` as *Sources Root*;
   `pyproject.toml` in the root already sets pytest's `pythonpath` to all `src` folders.
3. Run configuration for tests: pytest, working directory = repo root.

## Local PostgreSQL for tests

The DB tests create a fresh database per test and drop it afterwards. Connection via `TEST_PG_URL`
(default `postgresql+psycopg://postgres@localhost:5432/postgres`). Quickest way:

```bash
docker run -d --name cpms-test-pg -p 127.0.0.1:5432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18
```

If PostgreSQL is not reachable, DB tests are skipped, not counted as failures.

## Tests

```bash
python -m pytest                       # everything (incl. e2e RANDOM vs. MOCK, approx. 1-2 min)
python -m pytest -m "not db and not e2e"   # pure logic, no DB
python -m pytest services/cpms         # one service
python -m pytest tests/e2e -s          # end-to-end test with output
```

Markers: `db` (needs PostgreSQL), `e2e` (end-to-end test).

## Conventions

- Money amounts and quantities always `Decimal` (helpers in `cpms_common.decimals`), never `float`. As strings in JSON.
- Times always UTC, ISO 8601 with `Z` (`cpms_common.timeutil.iso`). Only tax_ledger computes deadlines in Europe/Berlin.
- SQLAlchemy Core 2 with `text()` SQL and psycopg 3, no ORM. Schema only via numbered files in `services/<svc>/migrations/NNN_name.sql`; never change existing migrations, always add a new one.
- Every service: `src/<package>/`, `tests/`, `Dockerfile` (build context = repo root, copies `libs/common` too), `compose.yml` (network `cpms-net` external), `<svc>.env.example`.
- No secrets in the repo. Only `*.env.example` with `CHANGE_ME`.
- Symbols: internally base asset (`ETH`), CEXE product `ETH-USDC`, Binance `ETHUSDC` (`cpms_common.symbols`).
- Idempotency: `client_order_id` is deterministic (UUIDv5), fills are booked exactly once via `fill_id`, tax_ledger deduplicates via `exchange` + `trade_id`.
- Code comments and docs in German, identifiers in English.

## Regenerating specs

`specs/tax_ledger_openapi.yml` is generated from the code:

```bash
python -c "import yaml;from sqlalchemy import create_engine;from tax_ledger.api import create_app;\
a=create_app(engine=create_engine('postgresql+psycopg://x@localhost/x'),migrate=False);\
yaml.safe_dump(a.openapi(),open('specs/tax_ledger_openapi.yml','w'),allow_unicode=True,sort_keys=False)"
```
