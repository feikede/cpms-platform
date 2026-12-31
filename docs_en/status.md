# Implementation status

> English translation of [`docs/status.md`](../docs/status.md). The German original is authoritative and is the one kept up to date.

As of 2026-12-31 (CPMS 0.1.6; 0.1.0 was the first implementation from the concept phase).
Guideline: rather runnable and tested than complete. What is missing is listed below as stub/TODO.

## Test status

`python -m pytest` in the repo root (local PostgreSQL required, see [development.md](development.md)): all tests green,
including the end-to-end test `tests/e2e/test_random_vs_mock.py` (RANDOM against MOCK, 6 h of simulated time
with a crash in ETH/SOL, worker restart, lost CEXE responses, reconciliation and empty outbox at the end).
Without PostgreSQL the DB tests are skipped (`make test-unit`).

## Changes 2026-12-31 (before the first LIVE run)

- **`RiskParams.version` = 1** (previously 0). Rainer increments it with every change of the code values.
- **CEXE LIVE: limit price rounded to the exchange price grid** (`tickSize` from `exchangeInfo`). CPMS sends
  `ask × 1.003` with up to 8 decimals; Binance rejects such prices (`PRICE_FILTER`), and CPMS would then have locked
  the product permanently. MOCK did not reveal this. If the filters are missing (Binance unreachable at startup),
  `/ready` reports it and reloads them; CPMS does not buy until then.
- **CEXE LIVE: lost orders.** If 60 s after creation Binance knows an order neither under `GET /order` nor in
  `allOrders`, CEXE reports it as `EXPIRED` without fills; CPMS then sells again with a new ID. When in doubt it stays
  `SUBMITTED`. CEXE only reports a final status once all fills are available (otherwise it would have sold twice).
- **Dashboard** starts with 1 day instead of 7 days.

## Changes 0.1.6 (2026-12-26)

- **Profit lock:** From +1 % peak profit the stop keeps at least half of it (`profit_lock_at`, `profit_lock_keep`).
  Stop kind and exit reason remain `TRAILING` / `TRAILING_STOP`.
- **Top-up only with the stop at the new break-even** (`topup_require_breakeven`, `topup_min_gap`). If it does not
  fit, the signal is rejected: externally `RISK_BUDGET`, internally `TOPUP_BREAKEVEN`. After the top-up the stop kind
  is `BREAKEVEN`.
- No migration, API unchanged. Switch off via `risk_params`: `profit_lock_at` = 0, `topup_require_breakeven` = false.
  After the deploy both rules also apply to open positions.
- **Backtest** (1 year of Binance minute quotes): hit rate TREND 50 → 59 %, RANDOM 49 → 57 %. The result stays
  negative (TREND about −0.21 % per trade after costs) and is not demonstrably better than before. Entries must
  improve before real money is used (stub 12).

## Changes 0.1.5 (2026-12-18)

- **CSIG: new signal system TREND** (`services/csig/src/csig/systems/trend_system.py`, `kind: trend`).
  Trend following: buy signal on a stable uptrend, entry after a small pullback, at most one signal per trend
  phase and coin, no SHORT signals. Rules and starting values in the functional spec, CSIG section.
  Added to `csig.yaml` as `TREND/trend_pb` for BTC, ETH, SOL, AVAX, UNI, HYPE, LINK, DOGE, LTC and enabled;
  RANDOM keeps running unchanged.
- Tests: `services/csig/tests/test_trend.py` with generated price series (stable trend, sideways, choppy rise,
  overextension, falling BTC, two trend phases, restart, stale quote) and one run against the real quotes DB.
- **Open:** the starting values are not calibrated. Before trading real money, replay TREND on the price
  history (yardstick: 0.3 to 1.5 % in 2 to 8 h, 3 to 6 signals per day). See stub 12 below.

## Changes 0.1.4 (2026-12-16)

- **`GET /v1/config` returned 500** (`Out of range float values are not JSON compliant: inf`). Cause: the
  last step of `k_steps` has the upper bound `Decimal("Infinity")`; FastAPI converts Decimal in lists to
  float, Starlette rejects `inf`. Now `/v1/config` returns all decimal values of `risk_params` as strings,
  including in lists (`k_steps`, `trend_weights`); the open upper bound appears as `"Infinity"`, as it is stored in
  `risk_params`. The output can be read back with `params.from_dict` (backup).
  Changed: `trend_weights` now comes as `["0.45", "0.35", "0.2"]` instead of numbers. `r_base` unchanged.
- **Safety net for all endpoints:** the API renders JSON with its own response class that
  replaces `inf`/`-inf`/`nan` with `null` instead of failing with 500.
- **`POST /v1/signals` with `Infinity`/`NaN` in `metrics`** ended with 500 (jsonb rejects the values). Now 400
  `Schemaverletzung` (schema violation).
- Tests: `services/cpms/tests/test_api_json.py`.

## Changes 0.1.3 (2026-12-13)

- **CSIG: `basket_id` per system in `csig.yaml`.** `basket_id` = group (e.g. `RANDOM`), `name` = variant
  (e.g. `random60`, `random120`). CSIG sends `basket_id` in `POST /v1/signals`; CPMS, as before, only stores the field
  (API unchanged, baskets deprecated). Without `basket_id`, `name` is used. CSIG rejects duplicate `name` values
  at startup because `name` forms the `signal_id`.

## Changes 0.1.2 (2026-12-11, from the trade retro of Dec 10/11)

- **Top-up limited to the risk budget per asset.** Previously every top-up got a fresh budget
  (0.5 % × f_T of equity), limited only by 30 % holding and 2 % total risk. As a result, e.g. BTC ran
  up to roughly 4 R loss with four top-ups. Now the initial buy and top-ups share one budget: the risk of the
  existing holding down to the (possibly raised) stop is deducted from the budget (limit `ASSET_RISK`,
  externally `RISK_BUDGET`). If the stop is above the entry price, the remaining risk is 0 and topping up is possible again.
- **Exit reason:** a stop that only rises minimally because S is recomputed hourly, while the price has never been
  above the entry price, stays `INITIAL`. An exit there is called `STOP_LOSS`, not `TRAILING_STOP`.

## Changes 0.1.1 (2026-12-11)

Unit bug fix (migration `services/cpms/migrations/002_risk_units.sql`, converts existing data):

- `r_unit` is now the risk **per unit** in USDC (E − initial stop), as described in the CPOS API.
  Previously it held the total risk of the position (quantity × (E − stop), usually 10–25 USDC). The total risk
  is now in `r_usdc` and is the basis for `net_r_multiple`; `unrealized_r` = (bid − E) / r_unit.
- `sigma_bar` is now the volatility **per 1-minute bar** (σ_eff / √60 = S / √720), dimensionless.
  Previously it held S (movement over 12 h). S at entry is now in `s_entry`.
- Initial stop: added dust (entry price 0) lowered the entry price E and thus the stop. E is now computed only
  from the purchased quantity.
- The stop/size computation (d_init, S = σ_h·√12) was correct; the initial stop is always between 1.5 % and 8 %.
- Test `test_tax_outbox` depended on a fixed date and is now clock-independent.

## Implemented

| Area | Status |
| --- | --- |
| `libs/common` | Configuration (`*_FILE` secrets), Decimal helpers, UTC time, symbols (BNB never tradable), migration runner with advisory lock, `QuoteReader` for the quotes DB, test helpers. |
| `services/postgres` | Init script: roles and DBs `quotes`, `cpms`, `tax_ledger`, `cexe`, passwords from Docker secrets. |
| `services/nginx` | Routing `/cpms/`, `/quotes/`, `/tax/api/`, `/tax/`; `/cpms/v1/signals` → 403; rate limit for quotes. |
| `services/quotes_job` | Per-minute fetch of `bookTicker` (bid/ask), plausibility check, gap filler from 1m klines, initial backfill (`backfill-gaps --initial-days 180`), view `price_hourly`, supercronic crontab. |
| `services/quotes_api` | `/prices`, `/currencies`, `/stats`, `/health` like the old `quotes_openapi.yml`, price = mid, `volume_24h` = 0, CORS. |
| `services/cexe` | API 1.1.0, idempotency, `DUPLICATE_CLIENT_ORDER_ID`, MOCK (slippage 1–5 bps, fee in BNB, balances in DB, fault injection), LIVE against Binance REST (signature, exchangeInfo filters, myTrades for exchange time, raw responses with SHA-256). |
| `services/csig` | Framework (intervals, instrument lists, timeout per system, retry on 5xx, deterministic `signal_id`), systems RANDOM and TREND (trend following). |
| `services/cpms` | Complete CPOS API; worker with risk check (trend T, volatility S, sizing, weight and exposure limits, cooldown, drawdown/RISK_HALT, bull-trap gate), trailing stops incl. break-even, time stop, RISK_OFF, order lifecycle with CEXE (timeouts, resolution via GET, partial fills, remainder sale, dust), reconciliation against `/balances`, BNB notice, NAV snapshots, outbox to tax_ledger (LIVE only). |
| `services/tax_ledger` | Executions (idempotent, MOCK → 422), manual movements, FIFO per asset/account, § 23 EStG holding period (Europe/Berlin), EUR valuation via EURUSDC, exemption limit €1,000, annual summary, export ZIP (CSV/JSON). Acceptance tests AT-01…18 from the requirements as tests. |
| `services/tax_ledger_ui` | Simple web UI for movements, manual executions, report and export. |
| `deploy/` | `network.sh`, `deploy.sh` (tag, build, up -d), `backup.sh` (pg_dump + age), Apache template. |

## Stubs and open items (TODO)

| No. | Where | What is missing |
| --- | --- | --- |
| 1 | `services/quotes_job/src/quotes_job/recalibrate.py` | **Recalibration every 48 h by backtest** is only a stub (procedure described in the docstring). Does not change any parameters. Table `cpms.risk_params` and role `cpms_recal` already exist. |
| 2 | `services/tax_ledger/.../service.py` `export_zip` | No `tax-report-YYYY.pdf`, no files `opening-tax-lots`, `reconciliation/*`, `evidence/*`. |
| 3 | `services/tax_ledger/.../engine.py` | Income under § 22 no. 3 EStG (e.g. staking) is not computed, only a warning. |
| 4 | `services/cexe/src/cexe/binance.py` | **LIVE mode never tested against the real exchange** (only against mocked HTTP responses). Check with a small amount before the first real-money run. |
| 5 | Quote fetching | Done: Binance lists **EURUSDC** (checked 2026-12-31 via `exchangeInfo`). |
| 6 | `services/quotes_job/Dockerfile` | Pin the SHA checksum for supercronic. |
| 7 | `services/nginx/nginx.conf` | IP allowlist for `/cpms/` is a placeholder (`203.0.113.10`). |
| 8 | `deploy/backup.sh` | Define off-host target and age key; no dedicated backup container. |
| 9 | Alerts | Channel open (functional specification, open question 12). Alerts are only in `cpms.alerts` and under `GET /v1/alerts`. |
| 10 | CPMS API | Unknown fields in the request are ignored (like CPOS); check whether this is desired. |
| 11 | Functional specification, open questions | Gross/net of `filled_base` at Binance, base holding in the account, parameter values (starting values from the risk concept). |
| 12 | `services/csig/src/csig/systems/trend_system.py` | **TREND not calibrated.** Starting values are estimates; evaluation script (replay on 180 days of minute quotes, return after 2/4/8 h, hit +0.5 % before −1 S) still missing. After a restart, the replay takes σ per hour from the DB; EMAs settle over 60 h. |
| 12 | Authentication | Basic Auth for `/tax/` and `/cpms/v1/control/` is in `deploy/apache/cpms.conf`; create the htpasswd file on the host and include the template in the VirtualHost. |

## Sensible next steps

1. Locally or on the server: start network, Postgres, quotes_job (backfill), CEXE in MOCK, CPMS, CSIG and let RANDOM run against MOCK for a few days.
2. Implement recalibration (stub 1).
3. Check CEXE LIVE with a minimal amount against Binance (stubs 4, 5).
