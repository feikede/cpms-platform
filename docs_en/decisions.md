# Decisions (Rainer)

> English translation of [`docs/decisions.md`](../docs/decisions.md). The German original is authoritative; new decisions are recorded there first.

Binding requirements from the concept phase (Claude project, 2026-12-06 to 2026-12-09).
If code or concept deviate from them, this list applies until Rainer decides otherwise.
Please add new decisions with a date (in the German original first).

## Name and interfaces

| Date | Decision |
| --- | --- |
| 2026-12-07 | The system is called **CPMS**. "CPOS" was an earlier attempt and only appears in old specs (`cpos_openapi.yml`, CEXE spec). Never call new code, docs or logs "CPOS". Exception: technical identifiers dictated by the old API (metric names `cpos_*`, network alias `cpos-api`). |
| 2026-12-07 | Externally, CPMS offers **the same REST API as CPOS** (`specs/cpos_openapi.yml`, 1.0.0). Signals come from CSIG via `POST /v1/signals`. |
| 2026-12-07 | **Baskets** are only marked as *deprecated* in CPMS and not developed further. No replacement for the mirror-signal lock. |
| 2026-12-08 | **Do not extend the CPOS API.** Log internal reasons (BULL_TRAP, sub-reasons) internally only; externally use an existing ReasonCode: `THIN_BOOK → SPREAD_TOO_WIDE`, otherwise `LOW_CONVICTION`. No `reason_detail`. |

## Trading, capital, positions

| Date | Decision |
| --- | --- |
| 2026-12-06 | Trading on **Binance against USDC**, exclusively via the execution service **CEXE** (REST, port 8099). CPMS never talks to the exchange directly. |
| 2026-12-06 | **Starting capital 5,000 USDC.** |
| 2026-12-06 | Target **3–5 trades/day**, **30–300 bps net** per trade, holding period **6–18 h**. |
| 2026-12-07 | **BTC is tradable** (unlike the old CPOS spec). **BNB never**: the BNB balance pays the Binance fees. BNB is not held as a position; only its minimum balance is monitored. |
| 2026-12-08 | If BNB falls below the minimum balance, CPMS **only issues a notice** (alert `BNB_LOW`). Rainer tops up BNB himself. |
| 2026-12-07 | **One position per symbol**, topping up allowed. **SHORT signal = full liquidation** of the position. |
| 2026-12-08 | Top up to **max. 30 % of equity held per asset** (approx. 8 tradable assets). Respect the **dust limit**: remainders below the Binance minimum order value cannot be sold and are carried as dust. |

## Risk and stops

| Date | Decision |
| --- | --- |
| 2026-12-06 | **Buy volume and stops depend on the trend**, trend T derived from **BTC**; stops additionally **depend on volatility** (S per coin). |
| 2026-12-06 | Stops are moved up (**trailing**); when broken, sell via CEXE. One-minute cadence is sufficient. |
| 2026-12-06 | **Crash emergency brake (RISK_OFF)** only tightens the stops, **no immediate sale**. |
| 2026-12-06 | In a **strong downtrend** (T ≤ −0.6) **no new positions**. |
| 2026-12-06 | **Recalibrate key parameters every 48 h by backtest** (signals from the last 30 days). |
| 2026-12-08 | **Bull-trap gate**: suspicious buy signals are **only discarded** (internally `BULL_TRAP` with subtype), no waiting for confirmation. |
| 2026-12-26 | **Profit lock in fixed percent**: from +1 % peak profit the stop keeps at least half of it (backtest, see `docs/status.md`). |
| 2026-12-26 | **Top-up only if the stop fits at the new break-even** (otherwise rejected, externally `RISK_BUDGET`, internally `TOPUP_BREAKEVEN`). |
| 2026-12-27 | **Rainer maintains `RiskParams.version` personally** (starting with 1): code values are only changed together with `version`. |

## Quotes

| Date | Decision |
| --- | --- |
| 2026-12-06 | Quote supply replaces the old Crypto Prices API (Coinbase): a **separate fetch process via cron** fetches **bid/ask against USDC from Binance every minute** into PostgreSQL. CPMS only reads from the DB. Kept separate so that CPMS deploys do not create gaps in the quotes. |
| 2026-12-06 | **Keep minute quotes permanently**, initial backfill **180 days** (at least 90). |
| 2026-12-08 | Quote fetching **always includes EURUSDC** (for tax valuation). BNBUSDC is also always fetched (fee valuation). |
| 2026-12-09 | **quotes-api**: separate read-only container on DB `quotes` with the interface of the old `/prices` (`specs/quotes_openapi.yml`), Binance data incl. EUR, CORS for the app domain, behind the proxy, independent of CPMS deploys. |

## Tax (tax_ledger)

| Date | Decision |
| --- | --- |
| 2026-12-08 | Tax evaluation (EUR, FIFO, annual report) is done by the **separate service tax_ledger** (requirements `specs/tax_ledger_req.docx` / `.md`). CPMS itself only computes in USDC and **reports every fill** to its API (idempotent, via an outbox). |
| 2026-12-08 | Manual bookings (deposits, withdrawals, BNB top-ups) via a separate tax_ledger API **with UI** (`tax_ledger_ui`). |
| 2026-12-09 | **MOCK fills must never go to tax_ledger.** Fixed rule, **no switch**. Secured twice: CPMS only enqueues into the outbox in LIVE mode (plus DB constraint against `MOCK-` IDs), tax_ledger rejects `MOCK-` trade IDs with 422 (plus DB constraint). |

## CEXE and CSIG

| Date | Decision |
| --- | --- |
| 2026-12-08 | CEXE is extended **backwards-compatibly to 1.1.0**: `fills[].fee_asset`, `fills[].exchange_trade_id`, `fills[].quote`, `fills[].ts` always exchange time + `ts_source`, `fees_by_asset`, `GET /orders/{id}/raw` with SHA-256. The old CPOS must keep working with 1.1.0. |
| 2026-12-06 | CEXE contract: `client_order_id` = idempotency key; 4xx no retry, 5xx retry with backoff; resolve timeouts only via `GET /orders/{id}`; only `MARKET` and `LIMIT_IOC`, no stop orders. |
| 2026-12-09 | CEXE and CSIG are **rebuilt in the monorepo**. CEXE has a **MOCK mode**: current quote from the quotes DB + 1–5 bps slippage. The mode is fixed at startup. |
| 2026-12-09 | **CSIG** is a framework that calls signal systems periodically (default 1 min), each with its own instrument list. First system **RANDOM**, probability per instrument and minute default **2/1440**. |
| 2026-12-09 | **First end-to-end test: RANDOM against MOCK.** |
| 2026-12-09 | CSIG runs on the same host in `cpms-net` and sends signals directly to `cpos-api:8098`. `/cpms/v1/signals` is blocked from outside. |

## Operations and deployment

| Date | Decision |
| --- | --- |
| 2026-12-09 | **One PostgreSQL instance in a container**, a separate DB and role per service (`cpms`, `quotes`, `tax_ledger`, `cexe`). Shared DB single point of failure consciously accepted. No host port. |
| 2026-12-09 | External Docker network **`cpms-net`**, **a separate compose file per service**. Only the proxy is reachable from outside. |
| 2026-12-09 | Host: **Apache2 on 80/443** (several domains) handles TLS and forwards by path (`/cpms/`, `/quotes/`, `/tax/`) to the NGINX container on `127.0.0.1:8088`. Firewall only **80, 443, 22 (SSH)**. Authentication for tax UI and `/cpms/v1/control/` at Apache (concept proposal). |
| 2026-12-31 | **LIVE start on 2027-01-01 with RANDOM and TREND**: both signal systems buy with real money, `csig.yaml` stays unchanged. |
| 2026-12-18 | CSIG: second system **TREND** (trend following, `basket_id: TREND`, `name: trend_pb`), instruments BTC, ETH, SOL, AVAX, UNI, HYPE, LINK, DOGE, LTC. **CPMS controls the exit**, TREND sends no SHORT signals. "0.3 to 1.5 % over 2 to 8 h" is only a yardstick for calibrating the signal logic. RANDOM keeps running during the test. |
| 2026-12-13 | CSIG: **`basket_id` in `csig.yaml`** = group of signal systems (e.g. RANDOM), `name` = variant (e.g. random60). CSIG sends `basket_id` in `POST /v1/signals` (existing, deprecated field, API unchanged); CPMS only stores it, no basket logic. If `basket_id` is missing, `name` is used. |
| 2026-12-09 | **Monorepo** in PyCharm, deploy via Git: check out tag, `compose build`, then `compose up -d` (`make deploy SERVICE=… TAG=…`). |
