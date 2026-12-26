<!-- Export of the Claude Doc "CPMS – Fachkonzept Positionsmanagement v0.1" (original: https://claude.ai/artifact/E4iUAKdyC6TABUSJRaQUHG), as of 2026-12-09. From now on the file in the repo is the maintained version. -->

> English translation of [`docs/fachkonzept.md`](../docs/fachkonzept.md). The German original is authoritative.

# CPMS – Functional Specification Position Management v0.1

Dec 6, 2026 · @Rainer Feike

## Purpose and system context

CPMS accepts buy signals from external systems, checks them against risk parameters and, on a positive decision, buys via CEXE on Binance against USDC. CPMS then manages the position, monitors its exit and regularly reconciles its bookkeeping with the actual holdings. In the CEXE spec the system is still called CPOS, the name of its predecessor.

The flow is: signal source → CPMS (acceptance, risk, position) → CEXE (execution) → exchange. CPMS never talks to the exchange directly. CPMS reads quotes from a PostgreSQL database that a separate quote fetching process fills with Binance quotes every minute. Everything CPMS knows about orders and holdings comes from the CEXE API.

**Out of scope:** tax evaluation (the job of tax\_ledger). CSIG and CEXE are rebuilt in the same repository and described in separate sections.

**Terms**

| Term | Meaning |
| --- | --- |
| Signal | Buy recommendation from an external source for a product, e.g. ETH-USDC |
| Order | An order to CEXE, uniquely identified by its `client_order_id` |
| Fill | A (partial) execution of an order at the exchange, uniquely identified by `fill_id` |
| Position | Held quantity of a coin with entry price, created from fills |
| Exposure | Market value of the positions in USDC |
| Equity | Free USDC plus exposure |

## Contradiction: Binance or Coinbase

The CEXE spec names Coinbase as the exchange for `quote_size`, but trading is supposed to happen on Binance. The product format `ETH-USDC` is also Coinbase style; Binance writes `ETHUSDC`. This must be clarified before risk parameters and booking logic are fixed, because the following points differ per exchange:

- **Fee currency:** At Binance, the fee of a buy is usually deducted from the purchased coin or paid in BNB. At Coinbase it is charged in USDC. This changes which quantity CPMS actually owns. The `fees` field in CEXE does not name a currency.
- **Minimum sizes and increments:** Minimum order value, quantity and price increments are exchange-specific and determine when CPMS does not place an order at all.
- **`time_in_force_sec` for LIMIT\_IOC:** IOC is executed immediately or discarded on both exchanges. A lifetime of 30 seconds fits a GTD order better. What CEXE does with it is open.

Converting `quote_size` → `base_size` for LIMIT\_IOC is needed for Binance too, because limit orders there also require a quantity. Probably only the comment is outdated. **Assumption until clarified:** CEXE trades on Binance; the mention of Coinbase in the spec is a leftover from an earlier version. Quotes will also come from Binance in future, which removes the mismatch between quote source and trading venue.

## External API and signal acceptance

Externally, CPMS offers the same REST API as CPOS (spec `cpos_openapi.yml`, version 1.0.0, in the project folder). The signal engine CSIG and existing dashboards do not need to change anything.

**Endpoints, taken over unchanged**

| Area | Endpoints |
| --- | --- |
| Signals | `POST /v1/signals`, `GET /v1/signals`, `GET /v1/signals/{signal_id}` |
| State | `GET /v1/state`, `/v1/positions`, `/v1/positions/{symbol}`, `/v1/position/{id}`, `/v1/orders`, `/v1/nav`, `/v1/nav/history`, `/v1/trades/retro` |
| Control | `POST /v1/control/pause`, `resume`, `flatten`, `flatten/{symbol}`, `reconcile`, `positions/{symbol}/stop` |
| Operations | `GET /v1/health`, `/v1/ready`, `/v1/config`, `/v1/alerts`, `POST /v1/alerts/{id}/ack`, `GET /v1/metrics` |

The basic rules of the CPOS spec still apply: amounts and quantities as decimal strings, times in ISO 8601 UTC, no authentication, access only in the internal Docker network and via NGINX with IP allowlist, `/v1/signals` limited to 30 requests per minute.

**Tradable coins.** Unlike the CPOS spec, BTC is tradable in CPMS. BNB is excluded because the BNB balance pays the Binance fees. A signal for BNB ends with `UNKNOWN_SYMBOL`.

**Baskets: deprecated.** Basket fields and values of the API (`basket_id`, `peers`, `BASKET_CONFLICT`, `positions_by_basket`) remain in the schema for compatibility. CPMS does not evaluate them.

**Signal acceptance flow**

1. `POST /v1/signals` only checks the schema, stores the signal as `PENDING` and responds immediately with 202. A known `signal_id` returns 200 `DUPLICATE` with the original decision, without processing it a second time.
2. The worker decides seconds later: `ACCEPTED`, `REJECTED` with exactly one `reason_code`, or `NOOP`, e.g. for SHORT without a holding. The result is available at `GET /v1/signals/{signal_id}`.
3. `side: LONG` means entry or top-up. `side: SHORT` means full liquidation of a holding (exit reason `SHORT_SIGNAL`), never short selling.
4. `validation: VETO` leads to `VETOED`, `DOWNGRADE` reduces the size by `DOWNGRADE_SIZE_FACTOR`. `ttl_sec` shortens the permitted signal age.
5. Signals are processed sequentially per symbol. That way every risk check sees the effect of the previous buy.

Rejections use the closed ReasonCode list of the CPOS spec. The checks in the next section map onto it, e.g. signal age to `STALE_SIGNAL`, a non-enabled product to `UNKNOWN_SYMBOL`, a running order to `POSITION_BUSY`, exposure to `WEIGHT_CAP`, free USDC to `INSUFFICIENT_USDC` and minimum size to `BELOW_MIN_ORDER`.

**Bull traps in the API.** The API stays unchanged. Externally CPMS reports an existing rejection reason: `SPREAD_TOO_WIDE` for `THIN_BOOK`, otherwise `LOW_CONVICTION`. `BULL_TRAP` and the sub-reason are only stored internally and appear in logs and metrics.

**Open API questions**

-
- Metrics are named `cpos_*` and `/v1/trades/retro` reports `cpos.trade-retro.v1`. Assumption: both stay as they are so that dashboards and evaluations keep working.
- In CPOS the exit reason `TIME_STOP` depended on `half_life_bars` from the signal metrics. Whether CPMS uses a time stop is defined by the risk concept.
- The risk states of the API (`ACTIVE`, `DEGRADED`, `HALT_ENTRIES`, `HALT_ALL`, `PAUSED`) are taken over. The risk concept must map its rules onto them.

## Risk check

A signal is only bought if all checks pass. The first failing check determines the rejection reason. All values in the table are placeholders and must be defined.

| No. | Check | Parameter | Placeholder |
| --- | --- | --- | --- |
| 1 | System ready to trade: kill switch off, CEXE `/ready` = 200, last reconciliation without mismatch | `kill_switch` | off |
| 2 | Signal not too old | `max_signal_age` | 60 s |
| 3 | Product enabled | `allowed_products` | BTC, ETH, SOL against USDC; BNB never |
| 4 | No open or unresolved order for this product | – | – |
| 5 | Cooldown since the last buy of this product has elapsed | `cooldown_per_product` | 30 min |
| 6 | Number of open positions below limit | `max_open_positions` | 5 |
| 7 | Exposure per asset after the buy below limit | `max_exposure_per_asset_pct` | 30 % of equity (fixed) |
| 8 | Total exposure after the buy below limit | `max_total_exposure_pct` | 80 % of equity |
| 9 | Realized and unrealized daily loss below limit | `max_daily_loss_pct` | 3 % of equity |
| 10 | Free USDC suffices after deducting the reserve and amounts tied up in execution | `usdc_reserve` | 50 USDC |
| 11 | Order size lies between exchange minimum and maximum | `min_order_usdc`, `max_order_usdc` | 10 / 500 USDC |
| 12 | Current price deviates at most x % from `reference_price` (only if supplied) | `max_price_deviation_pct` | 0.5 % |

**Protection against bull traps.** After the price check and before the size calculation, CPMS checks every buy and top-up for four characteristics of a bull trap. If one triggers, the signal is rejected internally with `BULL_TRAP` and a sub-reason. SHORT signals do not go through this check. Rules and starting values are in the [risk concept](https://claude.ai/artifact/RFBS6UUXAQMyYrWwn3yfq6) (see also [risk_concept.md](risk_concept.md)).

| Sub-reason | Characteristic |
| --- | --- |
| `OVEREXTENDED` | Price is too far above its 24-hour average |
| `FAILED_BREAKOUT` | Breakout above the last high has failed |
| `ISOLATED_SPIKE` | Coin rises strongly, BTC does not in the same period |
| `THIN_BOOK` | Spread is far above its usual value |

**Order size.** Assumption: the size is the minimum of the default size (`default_order_usdc`, e.g. 2 % of equity), the remaining headroom from checks 7 and 8, and the free USDC. If the result is below `min_order_usdc`, the signal is rejected rather than bought at a reduced size.

**Order type.** Assumption: `LIMIT_IOC` with `limit_price = current price × (1 + max_slippage)`, so that a thin order book does not lead to a bad market price. `MARKET` is the alternative when fill certainty matters more than price.

## Quote supply

Quotes come from Binance and are stored in a PostgreSQL database. A separate quote fetching process writes them every minute; CPMS only reads them. Quote fetching is started via Unix cron and is built and deployed independently of CPMS. This way there are no gaps in the quotes when CPMS is rebuilt or restarted.

**Quote fetch flow**

1. cron starts the process every minute (`* * * * *`). A run fetches the quotes, stores them and exits. There is no long-running process.
2. A single call to Binance `GET /api/v3/ticker/bookTicker` for all enabled symbols (e.g. BTCUSDC, ETHUSDC, SOLUSDC), always plus BNBUSDC for fees and EURUSDC for conversion to euros, returns bid and ask. This is public market data; no API key is needed.
3. Plausibility: bid > 0 and ask ≥ bid. Implausible values are not stored but logged.
4. Store in one transaction: one row per symbol with the minute (UTC, rounded down), bid, ask, fetch time and source `ticker`.
5. On error, up to 3 attempts with a short pause, at most 40 s in total. After that the minute stays empty. No values are invented.

**Protection against overlapping runs.** If a run takes longer than a minute, the next one must not write in parallel. The process takes a lock (`flock` in the cron entry or a PostgreSQL advisory lock) and exits immediately if it is taken. In addition, a unique key on symbol and minute prevents duplicate rows.

**Filling gaps and loading history.** A second cron job runs hourly, looks for missing minutes in the last 24 hours and fills them from Binance one-minute candles (`GET /api/v3/klines`, interval `1m`). Candles contain trade prices, not bid and ask. Backfilled rows therefore get source `kline` with the close price as bid and ask. They serve trend and volatility; for stops and limit prices only `ticker` rows count. On first start the same job loads 180 days of minute quotes (lower bound 90 days), which the [risk concept](https://claude.ai/artifact/RFBS6UUXAQMyYrWwn3yfq6) needs, and likewise for every newly enabled coin.

**Recalibration.** A third cron job runs every 48 hours. It recomputes the parameters for trend, volatility and stops by backtest on the stored minute quotes. Procedure, metrics and approval rules are in the [risk concept](https://claude.ai/artifact/RFBS6UUXAQMyYrWwn3yfq6). Like quote fetching, it runs separately from CPMS so that a CPMS deployment does not interrupt it.

**Data model `price_quote`**

| Column | Type | Meaning |
| --- | --- | --- |
| `symbol` | text | Binance symbol, e.g. `BTCUSDC` |
| `minute` | timestamptz | Minute in UTC; key together with `symbol` |
| `bid` | numeric | best bid in USDC |
| `ask` | numeric | best ask in USDC |
| `source` | text | `ticker` (live) or `kline` (backfilled) |
| `fetched_at` | timestamptz | actual fetch time |

Quotes are stored as decimals, never as floating-point numbers. Binance delivers them as text; they are taken over without going through float. A view provides hourly values for trend and volatility. Minute quotes are stored permanently and never deleted because the backtest recalibration needs them. With three coins that is about 1.6 million rows per year. CPMS maps Binance symbols to CEXE products via a fixed table (`BTCUSDC` ↔ `BTC-USDC`).

**Separation from CPMS.** Separate database quotes with its own write user for quote fetching (see deployment). CPMS reads with a read-only user. A CPMS schema update therefore does not touch the quote tables. The clock of the fetching host must be synchronized via NTP because `bookTicker` provides no timestamp and the minute is derived from local time.

**Use in CPMS**

- Current quote = most recent `ticker` row per symbol.
- **Fail closed:** If it is older than `max_price_age` (placeholder 2 min), missing or implausible, nothing is bought (reason `PRICE_STALE`), stops are not moved and CPMS raises an alert.
- Buy limit price from the ask, valuation and stop check from the bid.
- CPMS remembers the last processed minute. After a restart, missed minutes are caught up to update the high of each position. A stop, however, is only triggered at the current price.

**Monitoring.** Alert if the most recent `ticker` row is older than 3 minutes or if the gap filler had to fill more than a yet-to-be-defined number of minutes in a day. Both cron jobs write to a log.

Source: [Binance Spot API, Market Data endpoints](https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints)

## Quote API for web apps

Web apps (SPAs) fetch quote histories via a separate, read-only container `quotes-api` directly from the `quotes` database. It does not depend on CPMS and keeps running during a CPMS deploy. The interface is the same as that of the previous Crypto Prices API (`quotes_openapi.yml` in the project folder), only with Binance data. Existing web apps can therefore simply switch the address.

**Endpoints, taken over unchanged:** `GET /prices` (time range and currencies), `GET /currencies`, `GET /stats`, `GET /health`.

**Mapping Binance data to the old format**

| Field | Content in quotes-api |
| --- | --- |
| `fetch_id`, `timestamp` | the minute of the quote row, as milliseconds or ISO time |
| Keys in `quotes` | Base currency: `BTC`, `ETH`, `SOL`, `BNB` and `EUR` |
| `bid`, `ask` | from the quote table, in USDC |
| `price` | mid price from bid and ask |
| `volume_24h` | always 0; according to the old spec the field is not to be used anyway |

`EUR` has the same shape as the coins: USDC per euro, from EURUSDC.

**Extensions, all optional and backwards-compatible**

- Parameter `interval` with `1m` (default), `1h` or `1d`. From `1h` on, the API returns the values at the end of each interval.
- Field `source` per quote: `ticker` for live quotes, `kline` for backfilled minutes.
- Limit per request: for `1m` at most 7 days (placeholder), otherwise response 400 with a hint to `interval`.

The old spec delivers quotes as JSON numbers. This stays that way for compatibility. The precision is sufficient for display; CPMS and tax\_ledger compute only with the decimal values from the database.

**Access.** The container runs behind the proxy. CORS is enabled only for the web app's domain and only for `GET`. Quotes are not confidential, so no authentication is planned. The proxy rate-limits requests per IP. In the database, `quotes-api` uses its own role with read-only access to `quotes`.

## Position management

Positions are booked exclusively from fills, never from the order status. A fill is booked exactly once via its `fill_id`, even if CEXE returns it again with every status query.

**Data model**

| Object | Important fields |
| --- | --- |
| Signal | source, signal\_id, product\_id, state, rejection reason, timestamps |
| Order | client\_order\_id, position, side, type, requested size, limit price, CEXE status, filled\_base, filled\_quote, fees, exchange\_order\_id, attempts, last error |
| Fill | fill\_id, order, base, price, fee, ts |
| Position | product\_id, state, net quantity, entry value incl. fees, avg. entry price, realized profit, stop price, high since opening, opened and closed at |

**Position model:** There is at most one open position per symbol, as the API prescribes with `/v1/positions/{symbol}`. A further LONG signal tops the position up to the target weight (order intent `TOPUP`, event `TOPPED_UP`). Entry price and stop are then recomputed; the stop never decreases in the process. A top-up only happens if the stop then fits at the new break-even (Rainer, 2026-12-26).

**Position states** (from the API): `ENTRY_PENDING` (buy order running) → `OPEN` (at least one fill) → `EXIT_PENDING` (sell order running) → `CLOSED`. If an entry order buys nothing at all, the position ends as `CANCELLED`. `ERROR` marks a position that a human must check. Every change is stored as an event and delivered via the API, e.g. `OPENED`, `STOP_RAISED`, `EXIT_TRIGGERED`, `CLOSED` or `RECONCILED`. Orders carry an intent: `ENTRY`, `TOPUP`, `EXIT_SIGNAL`, `EXIT_STOP` or `EXIT_MANUAL`.

**Quantities and fees.** Binance deducts fees from the BNB balance, not from the purchased coin. The quantity of a position is therefore the sum of the fill quantities. The fee is converted to USDC with the BNB price at fill time and included in the entry value and realized profit. Still to be checked: whether CEXE reports `fees` in BNB and whether `filled_base` is gross.

If the BNB balance is insufficient, Binance deducts the fee from the traded coin again. Then the position quantities no longer match. CPMS therefore monitors the BNB balance and issues a notice (alert with severity WARN) when it falls below `min_bnb_balance` (placeholder: fees for 7 days).

## Trailing stop and sale

Every open position has a stop price that CPMS raises as the price rises and never lowers. If the price falls to or below the stop, CPMS sells the position via `MARKET SELL` through CEXE. CEXE has no stop orders resting at the exchange, so CPMS monitors the stop itself.

**Rules** (percentages are placeholders; the risk concept replaces them with volatility-dependent formulas)

1. **Initial stop** at the first fill: entry × (1 − `initial_stop_pct`), e.g. 3 %.
2. **Track the high:** with every new quote, the highest `bid` since opening is updated.
3. **Trailing:** new stop = max(old stop, high × (1 − distance)). The stop only rises, it never falls.
4. **Lock in profit quickly:** as soon as the `bid` reaches entry × (1 + `breakeven_trigger_pct`), e.g. 1.5 %, the stop is set at least to entry plus buy and sell fees. From then on the position can no longer make a loss, apart from price gaps.
5. **Distance tightens with profit:** below 2 % profit 3 % distance, 2 to 5 % profit 2 % distance, above 5 % profit 1 % distance. The steps are configurable.
6. **Trigger:** `bid` ≤ stop → position to `CLOSING`, `MARKET SELL` via CEXE. While `CLOSING`, the stop is not triggered again.

**Sale.** `base_size` = net quantity, rounded down to the quantity increment and at most the free balance. The sale goes through the same order lifecycle as a buy, with its own `client_order_id`, retry on 5xx and resolution via `GET`. If a remainder above the minimum size is left after a partial fill, it is sold immediately with a new ID. A remainder below that stays as dust. If CEXE rejects a stop sale on business grounds (4xx), CPMS raises an alert immediately because the position is then unprotected.

**Limits.** The stop is only checked when a new quote is available. Between two minute quotes the price can fall below the stop; the sale then happens correspondingly lower. If the quote source has been down for longer than `max_price_age`, the stop is neither moved nor triggered; CPMS raises an alert. Stop price, high and the history of every change are stored so that a restart loses nothing.

Besides the stop, a SHORT signal, a manual liquidation via `/v1/control/flatten` or a risk halt end the position. A stop can be raised manually via `/v1/control/positions/{symbol}/stop`; the API rejects a reduction with 409. The stop types of the API are `INITIAL`, `BREAKEVEN`, `TRAILING` and `MANUAL`.

## Order lifecycle with CEXE

CPMS assigns the `client_order_id` itself, stores it before the first send and uses it for every retry of the same intent. That way even a crash in the middle of sending cannot create a second exchange order.

&#91;embedded content: order lifecycle · 7 states\]

Every unclear outcome leads back into the regular flow via `GET`. Only a `GET 404` allows resending, and even then with the same ID.

**Idempotency**

- The ID is derived deterministically from the signal (UUIDv5 from `source` + `signal_id` + attempt number). After a restart CPMS generates the same ID for the same signal.
- Flow: store order locally as `NEW` → `POST /orders` → store response. A restart finds all orders in `NEW` or `UNKNOWN` and resolves them via `GET` before new signals are processed.
- A new ID is only issued when the old order has definitively ended without a fill and CPMS deliberately decides on a new buy.

**Reaction to `POST /orders` responses**

| Response | Meaning | CPMS reaction |
| --- | --- | --- |
| 200, status `FILLED` | executed | book fills, complete order |
| 200, status `PENDING`, `SUBMITTED`, `PARTIALLY_FILLED` | still running | book existing fills, keep polling via `GET` |
| 200, status `EXPIRED`, `CANCELLED` | ended | book fills anyway: these states can also contain partial fills |
| 200, status `REJECTED` | rejected | reject order and signal with `reject_reason` |
| 400 | business rejection | no retry, store reason; special cases below |
| 503 and other 5xx | technical failure | retry with the same ID and backoff |
| Timeout, connection drop | outcome unknown | order to `UNKNOWN`, resolve via `GET` |
| other 4xx (not in the spec) | unexpected | treat like 400 and raise an alert |

**Special cases for 400**

- `INSUFFICIENT_FUNDS`: CPMS's own calculation of free USDC was wrong. Trigger a balance reconciliation immediately.
- `DUPLICATE_CLIENT_ORDER_ID`: Contradicts the promise that a repeated POST returns the state. Probably means "same ID, different content". CPMS then does not book the order as rejected but resolves it via `GET` and raises an alert.
- `MIN_SIZE`, `MAX_SIZE`, `UNKNOWN_PRODUCT`, `TRADING_DISABLED`: indicates wrong configuration. Block the product until checked.

**Retry on 5xx.** Exponential backoff with jitter, placeholder 1, 2, 4, 8, 16 s, at most 5 attempts. After that CPMS does not simply give up: a `GET` clarifies whether CEXE knows the order after all. Only on 404 is it considered never created. If the signal has expired in the meantime, it is not resent, but an already known order is still tracked.

**Resolution after timeout.** According to the spec, `GET /orders/{client_order_id}` is the only permitted way.

- 200: take over the state and continue as in the table. `SUBMITTED` also means "not yet visible at the exchange", so keep polling.
- 404: CEXE does not know the order, so it never reached CEXE. A new POST with the same ID is safe.
- GET itself fails: retry with backoff. As long as the order is `UNKNOWN`, the product stays blocked for new buys. Alert after `max_unknown_duration` (placeholder 5 min).

**Polling running orders.** `GET` at intervals of placeholder 2 s. For `LIMIT_IOC` until `time_in_force_sec` plus buffer, for `MARKET` until placeholder 60 s. If the order is still open afterwards: `DELETE /orders/{id}`, then fetch the final state via `GET` and book its fills.

**Partial fills.** What is filled gets booked, regardless of the final status. CPMS checks that Σ fill quantities = `filled_base`, otherwise alert. Assumption: for a partially filled buy order the remainder is not bought later; the position starts with the filled quantity. For a partially filled sell order the remainder is sold with a new order and a new ID.

**Note:** According to the spec, `GET /orders` (list) is for diagnostics only and is not used by CPMS. CPMS therefore only sees orders whose ID it knows itself. CPMS detects foreign orders on the account only indirectly via the balance reconciliation.

## Balance reconciliation

CPMS periodically (placeholder every 5 min) reconciles its position bookkeeping against the exchange balance from `GET /balances`. The reconciliation also runs at startup, after `INSUFFICIENT_FUNDS` and after every resolved `UNKNOWN` order.

**Flow**

1. Update all locally unfinished orders via `GET /orders/{id}` and book new fills.
2. Fetch `GET /balances`. Total balance per asset = `balances`, free = `balances − holds` (calculation rule from the spec).
3. Compare per asset: expected balance = sum of the open positions net + known base holding. Assets with an order currently running are skipped in this pass because balance and booking can briefly diverge.
4. Take over free USDC as the basis for the risk check. For USDC the exchange balance is the truth; reconciling against an internal cash ledger is not planned.

**Assessing a mismatch**

| Mismatch | Reaction |
| --- | --- |
| within tolerance (placeholder: one quantity increment or dust limit) | log |
| exchange has more than booked | block product for buys, alert. Cause usually foreign buys or missing fills |
| exchange has less than booked | block product, alert. Sales only up to the actually free balance |
| `/balances` unreachable or `as_of` older than the last booked fill | treat reconciliation as failed, no new buys until the next successful run |

**Assumption:** CPMS never corrects mismatches automatically. A block is lifted by a human after checking, if necessary with a manual correction booking. This presupposes that the account belongs to CPMS alone or that the foreign holding is recorded as base holding.

**BNB.** The BNB balance is not a trading holding and is not reconciled against positions. The reconciliation only checks whether it is above `min_bnb_balance`. Below that, CPMS issues a notice. The operator tops up BNB himself; CPMS never buys BNB. New buys remain allowed.

## Connection to the tax service tax\_ledger

Tax evaluation is not part of CPMS but of the separate service tax\_ledger (requirements: `tax_ledger_req.docx` in the project folder). CPMS reports every booked fill to the tax\_ledger API. Euro valuation, FIFO lots, USDC and BNB gains, annual report and export for the tax office are handled by tax\_ledger. CPMS itself continues to compute only in USDC, i.e. trading performance, not tax.

**What CPMS reports per fill** (field names from the TradeExecution entity of the requirements)

| Field | Source in CPMS |
| --- | --- |
| `exchange`, `account_id` | configuration, e.g. `binance` |
| `trade_id` | `fills[].exchange_trade_id` from CEXE (new, see below) |
| `order_id` | `exchange_order_id`, plus `client_order_id` |
| `executed_at` | `fills[].ts`, from CEXE 1.1 always the exchange time |
| `symbol`, `base_asset`, `quote_asset`, `side` | e.g. `BTCUSDC`, `BTC`, `USDC`, `BUY` |
| `base_quantity`, `execution_price`, `quote_quantity` | `fills[].base`, `price` and `quote` (new), full decimal precision |
| `fee_asset`, `fee_quantity` | `fills[].fee_asset` (new) and `fee` |
| Raw data | unmodified exchange responses from `GET /orders/{id}/raw` (new) with SHA-256 |

CPMS does not send euro values. tax\_ledger does its own valuation and stores the rate it used. The rates for this are in the quotes database: quote fetching continues to fetch EURUSDC and BNBUSDC every minute.

**Delivery.** Reporting must never hold up trading. CPMS writes every fill into an outbox in its database when booking it, in the same transaction. A separate step sends the outbox to tax\_ledger and retries with backoff on errors. Duplicate reports are harmless because tax\_ledger deduplicates via `exchange` and `trade_id`. If a report stays unsent for longer than 1 hour (placeholder), CPMS raises an alert.

**Limits and open points**

- **Bookings outside CPMS.** CPMS does not see deposits, withdrawals and BNB top-ups. For these, tax\_ledger gets its own API for manual bookings, operated via a UI. This is outside CPMS.
- The tax\_ledger API is not yet described. Assumption: one idempotent `POST` per fill.

**Change to CEXE (version 1.1.0, backwards-compatible)**

So far CEXE provides no fee currency, no reliable fill time and no original exchange responses. The extension only adds fields and one endpoint. Nothing is renamed, removed or changed in meaning, and no request gets a new mandatory field. Existing clients such as the old CPOS keep running unchanged as long as they ignore unknown JSON fields.

| Change | Content | Why compatible |
| --- | --- | --- |
| `fills[].fee_asset` | currency of this fill's fee, e.g. `BNB` | new optional field |
| `fills[].exchange_trade_id` | exchange trade ID; `fill_id` stays as before | new optional field |
| `fills[].quote` | value of the fill in quote currency, as reported by the exchange | new optional field |
| `fills[].ts` | always filled with the exchange's execution time | schema stays `nullable`, only the promise gets stronger |
| `fills[].ts_source` | `EXCHANGE` or, if the exchange provides none, `CEXE_RECEIVED` | new optional field |
| `fees_by_asset` | sum of fees per currency, e.g. `{"BNB": "0.00012"}` | new optional field; `fees` stays unchanged |
| `GET /orders/{client_order_id}/raw` | all unmodified exchange responses for the order, each with receive time and SHA-256 checksum | new endpoint, old clients do not call it |

CEXE keeps the original responses for at least 90 days (placeholder); CPMS passes them on to tax\_ledger before that. Before the switch, check whether the old CPOS actually ignores unknown fields.

## CEXE: rebuild with MOCK mode

CEXE is completely rebuilt in the same repository. The interface stays CEXE 1.1.0 as described above. So CPMS does not notice whether it is talking to the old or the new CEXE. New is an operating mode that is fixed at startup (`CEXE_MODE`):

- `LIVE`: trading on Binance.
- `MOCK`: trading against a simulated account, without a connection to Binance.

The mode is shown in `GET /config` and `GET /ready`. A change is only possible with a restart, so that LIVE and MOCK are never mixed.

**MOCK mode rules**

| Topic | Behavior |
| --- | --- |
| Execution price | most recent `ticker` quote from the quotes database plus slippage: buy at ask × (1 + s), sell at bid × (1 − s). s is random per order between 1 and 5 bps. |
| Quote too old or missing | response 503, like an unreachable exchange |
| `MARKET` | immediately `FILLED` with one fill. Buy quantity = `quote_size` / price, rounded down to the quantity increment. |
| `LIMIT_IOC` | `FILLED` if the execution price respects the limit, otherwise `EXPIRED` without fill |
| Fees | 0.075 % of the value in BNB, converted with BNBUSDC; `fee_asset` = `BNB` (placeholder) |
| Account | own balance tables in the `cexe` database, configurable starting balance (placeholder: 5,000 USDC, 1 BNB). `/balances` reads from them, `holds` are always 0. |
| Checks | as at Binance: minimum size, quantity increment, sufficient balance, each with the known 4xx reasons |
| IDs and raw data | `exchange_trade_id` with prefix `MOCK-`, `/orders/{id}/raw` returns the simulated response, marked as such |

Proposal for tests: on request, MOCK mode can inject errors, i.e. timeouts, 503 and delayed fills with configurable probability. This allows testing CPMS's retry and resolution logic.

**MOCK and tax (fixed rule, Rainer 2026-12-09).** Fills from MOCK mode never go to tax\_ledger. This is not a setting and cannot be switched off: the CPMS outbox only accepts a fill if CEXE runs in `LIVE` mode, and tax\_ledger additionally rejects every fill with `exchange_trade_id` prefix `MOCK-`. tax\_ledger is tested with its own test data, not with MOCK fills.

## CSIG: framework for signal systems

CSIG is also rebuilt. It is a framework that periodically calls several signal systems and sends their signals to CPMS. The systems assess the market based on the quotes database, which CSIG only reads.

**Flow per run** (default: every minute, configurable per system)

1. CSIG calls each active system with the time of the run and its instrument list.
2. The system reads the quotes it needs and returns zero or more signals.
3. CSIG sends each signal to CPMS via `POST /v1/signals`, in the format of the CPOS API.
4. Responses and errors are logged. A faulty or too slow system only aborts its own run, not the others.

**Configuration per system**

| Parameter | Meaning | Example |
| --- | --- | --- |
| `basket_id` | group of signal systems, sent along as `basket_id`; if missing, `name` is used | `RANDOM` |
| `name` | variant within the group, unique; sent as `strategy` and forms the `signal_id` | `random60` |
| `kind` | implementation of the system; if not given, `name` in lower case | `random` |
| `enabled` | system on or off | `true` |
| `interval_sec` | interval between runs | 60 |
| `instruments` | instruments the system assesses | BTC, ETH, SOL |
| further parameters | system-specific | see RANDOM |

**Signals.** `signal_id` is deterministic from system, symbol and minute of the run. If CSIG repeats a report after an error, CPMS therefore recognizes it as `DUPLICATE`. `signal_ts` is the minute of the run, `ttl_sec` is configurable per system (placeholder 120 s). `basket_id` is only sent along for attribution; CPMS stores the field but does not evaluate it (baskets deprecated in the API).

**First system: RANDOM.** Per run and instrument, RANDOM sends a buy signal (`side: LONG`) with probability `p`, default `p` = 2/1440. At a one-minute cadence that is on average two signals per instrument and day. RANDOM does not send sell signals; positions end via the stops. If an instrument's quote in the quotes database is stale, RANDOM sends no signal for it. For reproducible tests, the seed of the random number generator is configurable.

**Second system: TREND (trend following, 2026-12-18).** TREND sends a buy signal when a coin has been rising calmly and steadily for several hours, is not yet overextended, and turns up again after a small pullback. It works on the mid price of the minute quotes; all thresholds are multiples of the coin's hourly volatility σ (as in the risk concept, floor 0.7 × 30-day median, S = σ · √12). The target "0.3 to 1.5 % over 2 to 8 hours" is only a yardstick for calibrating the signal logic. CPMS controls the exit via stops and time stops; TREND sends no SHORT signals (Rainer, 2026-12-18).

| No. | Check | Rule (starting value) |
| --- | --- | --- |
| 1 | Direction | EMA 1 h > EMA 4 h > EMA 12 h for at least 2 h (checked every 30 min), EMA 4 h higher than 60 min ago |
| 2 | Strength | 6-h return between 0.8 and 2.5 × σ · √6, at least 0.8 % |
| 3 | Stability | R² of a line through ln(price) over the last 6 h ≥ 0.6; efficiency (net move / sum of single moves) over 4 h ≥ 0.3; largest pullback in the 6-h window ≤ 0.6 × σ · √6 |
| 4 | Not overextended | distance to 24-h EMA ≤ 1.5 × σ · √24; rise in 60 min ≤ 1.5 σ; price at most 0.15 S below the 2-h high (stricter than the bull-trap gate) |
| 5 | Market | BTC 6-h return ≥ −0.5 × σ_BTC · √6; other coins must rise more than BTC over 6 h |
| 6 | Data | spread ≤ 2 × 24-h median, quote at most 3 min old, at most 5 % gaps in the 24-h window |

Entry `pullback` (default): within the last 90 min the price was at most 0.25 σ above the EMA 1 h, and it is now above the high of the last 15 min. Alternative `breakout`: price above the 6-h high. After a signal the coin is locked for TREND until the trend phase ends (EMA 1 h below EMA 4 h or price more than 0.5 × σ · √4 below EMA 4 h), but at least 8 h. State is kept in memory; on start TREND silently replays the last 12 h and so restores the locks. Indicators are sent in `metrics` (`z6`, `r6_pct`, `r2`, `er`, `dd_sigma`, `dist_ema24_sigma`, `r60_sigma`, `sigma_h`, `btc_r6_pct`), the entry mode in `notes`. In `csig.yaml` TREND runs as `basket_id: TREND`, `name: trend_pb`, on the same nine coins as random60; RANDOM keeps running (Rainer, 2026-12-18).

## First end-to-end test: RANDOM against MOCK

The first test of the overall system runs with CSIG in system RANDOM and CEXE in MOCK mode, with real Binance quotes from the quotes database. It checks the whole chain without real money.

- [ ] Signals arrive, are checked and accepted or rejected with a reason.
- [ ] Buys lead to positions with an initial stop; the stops trail and trigger sales.
- [ ] Repeated signals and orders do not create duplicate bookings.
- [ ] The balance reconciliation against the MOCK account shows no mismatch.
- [ ] A CPMS deploy during the test loses no quotes, signals or positions.
- [ ] With errors injected in MOCK mode, CPMS resolves every order correctly.

The duration of the test is open; proposal: at least 7 days.

## Deployment

All services run as Docker containers on one host and share one PostgreSQL instance, which itself runs in a container. They are connected via the external Docker network `cpms-net`. Each service has its own compose file and is deployed on its own. This way CPMS can be rebuilt without touching quote fetching, the database or tax\_ledger.

**Containers**

| Container | Task | Reachable |
| --- | --- | --- |
| `postgres` | one instance with the databases `cpms`, `quotes`, `tax_ledger`, `cexe` | only in `cpms-net`, no host port |
| `quotes-job` | cron in the container: quote fetching every minute, gap filler hourly, recalibration every 48 h | no ports |
| `quotes-api` | read-only quote API for web apps | via the proxy |
| `csig` | framework for signal systems, sends to `cpos-api` | no ports |
| `cpms-api` | CPOS-compatible API, network alias `cpos-api` | port 8098 in `cpms-net` |
| `cpms-worker` | trading logic, exactly one instance | no ports |
| `cexe` | execution, mode `LIVE` or `MOCK` | port 8099 in `cpms-net` |
| `tax-ledger` | tax service with API and UI | via the proxy |
| `proxy` | NGINX: routing, IP allowlists and limits behind the host's Apache | only 127.0.0.1:8088 on the host |
| `pg-backup` | daily `pg_dump`, encrypted to a target outside the host | no ports |

The names `cexe` and `cpos-api` correspond to the server addresses in the existing specs (`http://cexe:8099`, `http://cpos-api:8098`). Existing configurations therefore keep working.

**Database roles.** Each service gets its own database and its own role and cannot change other services' tables. Quote fetching writes to `quotes`. CPMS and tax\_ledger only read there.

```sql
-- Sketch, runs on the first start of postgres. The passwords are set by a
-- preceding shell script as psql variables from the secret files.
CREATE ROLE quotes_writer LOGIN PASSWORD :'quotes_writer_pw';
CREATE ROLE quotes_reader NOLOGIN;
CREATE ROLE cpms_app      LOGIN PASSWORD :'cpms_app_pw' IN ROLE quotes_reader;
CREATE ROLE tax_ledger_app LOGIN PASSWORD :'tax_ledger_app_pw' IN ROLE quotes_reader;
CREATE ROLE quotes_api    LOGIN PASSWORD :'quotes_api_pw' IN ROLE quotes_reader;
CREATE ROLE csig_app      LOGIN PASSWORD :'csig_app_pw' IN ROLE quotes_reader;
CREATE ROLE cexe_app      LOGIN PASSWORD :'cexe_app_pw' IN ROLE quotes_reader;

CREATE DATABASE quotes     OWNER quotes_writer;
CREATE DATABASE cpms       OWNER cpms_app;
CREATE DATABASE tax_ledger OWNER tax_ledger_app;
CREATE DATABASE cexe       OWNER cexe_app;

\connect quotes
GRANT USAGE ON SCHEMA public TO quotes_reader;
ALTER DEFAULT PRIVILEGES FOR ROLE quotes_writer IN SCHEMA public
  GRANT SELECT ON TABLES TO quotes_reader;
```

The recalibration writes its parameters with its own role into a table of the `cpms` database. The role may only change this table.

**Create once**

```bash
docker network create cpms-net
docker compose -f postgres/compose.yml up -d
```

**Example: database** (`postgres/compose.yml`)

```yaml
services:
  postgres:
    image: postgres:18
    container_name: postgres
    restart: unless-stopped
    environment:
      POSTGRES_PASSWORD_FILE: /run/secrets/pg_superuser_pw
    secrets: [pg_superuser_pw]
    volumes:
      - pgdata:/var/lib/postgresql
      - ./init:/docker-entrypoint-initdb.d:ro
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 10s
      retries: 5
    networks: [cpms-net]

volumes:
  pgdata:

secrets:
  pg_superuser_pw:
    file: ./secrets/pg_superuser_pw

networks:
  cpms-net:
    external: true
```

**Example: quote fetching** (`quotes-job/compose.yml`)

```yaml
services:
  quotes-job:
    build: .
    container_name: quotes-job
    restart: unless-stopped
    environment:
      QUOTES_DB_URL_FILE: /run/secrets/quotes_db_url
      SYMBOLS: BTCUSDC,ETHUSDC,SOLUSDC,BNBUSDC,EURUSDC
    secrets: [quotes_db_url]
    # Crontab in the image, run e.g. with supercronic:
    #   * * * * *    flock -n /tmp/fetch.lock   fetch-quotes
    #   7 * * * *    flock -n /tmp/backfill.lock backfill-gaps --hours 24
    #   15 3 */2 * * flock -n /tmp/recal.lock   recalibrate
    networks: [cpms-net]

secrets:
  quotes_db_url:
    file: ./secrets/quotes_db_url

networks:
  cpms-net:
    external: true
```

**Example: CPMS** (`cpms/compose.yml`)

```yaml
services:
  cpms-api:
    image: cpms:${CPMS_VERSION}
    command: api
    restart: unless-stopped
    env_file: ./cpms.env
    healthcheck:
      test: ["CMD", "curl", "-fs", "http://localhost:8098/v1/health"]
      interval: 15s
    networks:
      cpms-net:
        aliases: [cpos-api]

  cpms-worker:
    image: cpms:${CPMS_VERSION}
    command: worker
    restart: unless-stopped
    env_file: ./cpms.env
    deploy:
      replicas: 1
    networks: [cpms-net]

networks:
  cpms-net:
    external: true
```

`cpms.env` contains the connections to `cpms` (role `cpms_app`), to `quotes` (read-only), to CEXE (`http://cexe:8099`) and to tax\_ledger. Passwords are in files under `secrets/` and do not belong in the repository.

**External access via the host's Apache.** An Apache already runs on the host on 80 and 443 for several domains. The firewall only lets 80, 443 and 22 (SSH) through. That does not change: Apache remains responsible for TLS and certificates and forwards by path to the NGINX container. The container only binds to `127.0.0.1:8088` (port as placeholder) and is not reachable from outside.

| External path | NGINX forwards to | Protection |
| --- | --- | --- |
| `/cpms/` | `cpms-api:8098` | only allowlisted IPs, signal endpoint blocked; `/cpms/v1/control/` additionally with authentication |
| `/quotes/` | `quotes-api` | rate limit per IP |
| `/tax/` | `tax-ledger` | authentication at Apache |

**Example Apache** (in the existing VirtualHost on 443, modules `proxy`, `proxy_http` and `headers` enabled)

```apache
ProxyPreserveHost On
RequestHeader set X-Forwarded-Proto "https"

ProxyPass        /cpms/   http://127.0.0.1:8088/cpms/
ProxyPassReverse /cpms/   http://127.0.0.1:8088/cpms/
ProxyPass        /quotes/ http://127.0.0.1:8088/quotes/
ProxyPassReverse /quotes/ http://127.0.0.1:8088/quotes/
ProxyPass        /tax/    http://127.0.0.1:8088/tax/
ProxyPassReverse /tax/    http://127.0.0.1:8088/tax/

<Location /tax/>
  AuthType Basic
  AuthName "tax_ledger"
  AuthUserFile /etc/apache2/cpms.htpasswd
  Require valid-user
</Location>
<Location /cpms/v1/control/>
  AuthType Basic
  AuthName "cpms control"
  AuthUserFile /etc/apache2/cpms.htpasswd
  Require valid-user
</Location>
```

**Example NGINX container** (excerpt, strips the path prefix)

```nginx
# Real client IP from Apache's header, otherwise NGINX only sees 127.0.0.1
set_real_ip_from 172.16.0.0/12;
set_real_ip_from 127.0.0.1;
real_ip_header   X-Forwarded-For;

limit_req_zone $binary_remote_addr zone=quotes:1m  rate=10r/s;

location /cpms/ {
  allow 203.0.113.10;   # e.g. machine with dashboard, placeholder
  deny  all;
  proxy_pass http://cpos-api:8098/;
}
location = /cpms/v1/signals {
  return 403;           # signals only come internally from CSIG
}
location /quotes/ {
  limit_req zone=quotes burst=20;
  proxy_pass http://quotes-api:8097/;
}
location /tax/ {
  proxy_set_header X-Forwarded-Prefix /tax;
  proxy_pass http://tax-ledger:8000/;
}
```

The `real_ip_header` line is important. Without it, NGINX sees every request as coming from Apache, and the IP allowlist and per-IP rate limit have no effect.

**Authentication.** Authentication for the tax\_ledger UI sits at Apache. TLS and the domains are already there, and a request without authentication never even reaches Docker. The same applies to the CPMS control commands (`/v1/control/...`). The CPOS API has no authentication of its own, and without this protection anyone with an allowlisted IP could liquidate all positions.

**Path prefixes, web apps and CORS**

- Web apps under a prefix need it as base path, e.g. `base: '/tax/'` at build time, and call their API relatively.
- tax\_ledger gets its prefix via `X-Forwarded-Prefix` so that links and redirects are correct.
- If a web app is on the same domain as `/quotes/`, no CORS is needed. CORS is only needed for apps on another domain of the Apache. NGINX then enables exactly that domain for `/quotes/`.
- CSIG runs on the same host in the `cpms-net` network and sends signals directly to `http://cpos-api:8098/v1/signals`, without Apache and NGINX. The signal endpoint is blocked from outside. The limit of 30 signals per minute from the CPOS spec therefore no longer applies at the proxy; CPMS catches duplicate signals via the `signal_id`.

**Deploying CPMS.** Build first, then restart briefly. Building runs while the old containers keep trading. They are only stopped at `up`, which replaces only `cpms-api` and `cpms-worker`:

```bash
cd cpms
docker compose build
docker compose up -d
```

For this, the compose file has `build: .` next to `image: cpms:${CPMS_VERSION}` for each container. Quote fetching keeps running in the meantime, and the outbox to tax\_ledger catches up on missed reports. While the worker restarts, no stops are checked. After startup it catches up on the missed minutes to update the highs.

**Consciously accepted risk.** The single database is a shared point of failure. A PostgreSQL update or outage stops all services at once, including stop monitoring. For a system of this size that is acceptable. Database updates are therefore planned and applied in calm market phases. Safeguards are the daily backup and health checks on all containers.

## Repository structure

All components live in one Git repository, which is opened as one PyCharm project. Each service has its own folder with `Dockerfile`, `compose.yml`, `pyproject.toml`, `src/` and `tests/`.

```text
cpms-platform/
├── README.md
├── .gitignore            # .env, secrets/, .idea/workspace.xml, __pycache__
├── .env.example          # template, never put the real .env into Git
├── Makefile              # make deploy SERVICE=cpms
├── deploy/
│   ├── network.sh        # docker network create cpms-net
│   ├── deploy.sh         # git checkout <tag>, compose build, compose up -d
│   ├── backup.sh         # pg_dump
│   └── apache/cpms.conf  # ProxyPass lines for the host Apache
├── libs/
│   └── common/           # DB access, logging, configuration, decimal and time helpers
├── services/
│   ├── postgres/         # compose.yml, init/
│   ├── nginx/            # compose.yml, nginx.conf
│   ├── quotes_job/       # quote fetching, gap filler, recalibration
│   ├── quotes_api/       # read-only quote API for web apps
│   ├── csig/             # src/csig/{framework,systems/random,systems/trend}
│   ├── cpms/             # src/cpms/{api,worker,risk,stops,reconcile,outbox}, migrations/
│   ├── cexe/             # src/cexe/{api,binance,mock}, migrations/
│   ├── tax_ledger/       # API, migrations/
│   └── tax_ledger_ui/    # web app for manual bookings
├── specs/                # cpos_openapi.yml, cexe_openapi.yml (1.1.0), quotes, tax_ledger
├── docs/                 # functional specification, risk concept, operations
└── tests/
    └── e2e/              # end-to-end test RANDOM against MOCK
```

**From development to production.** A clone of the repository lives on the server. `deploy.sh` fetches a Git tag, for example `v1.4.0`, and rebuilds and restarts only the given service: `make deploy SERVICE=cpms`. Postgres and quote fetching remain untouched. Secrets live only on the server in `.env` and `secrets/`. Database migrations run when the respective service starts.

**PyCharm.** One interpreter per service. `libs/common` and the `src` folders are marked as Sources Root. `libs/common` is built into every image, so the build context is the repository root.

## Open questions and assumptions

The first five questions determine the booking logic and should be clarified before implementation.

| No. | Question | Assumption in v0.1 |
| --- | --- | --- |
| 1 | Does CEXE trade on Binance or Coinbase? Which product IDs, minimum sizes and increments apply? | Binance; the Coinbase mention in the spec is outdated |
| 2 | In which currency are `fees`, and is `filled_base` gross or net? Is BNB fee payment active? | Fees in BNB (clarified); whether CEXE delivers filled\_base gross remains to be checked |
| 3 | Are initial stop, break-even threshold and distance steps of the trailing stop right? | Trailing stop in CPMS, sell signals come as SHORT via the API |
| 4 | Quote interval and quote source | Clarified: every minute from Binance, separate cron process |
| 5 | Does the exchange account belong to CPMS alone, and is there a base holding? | exclusive, no base holding |
| 6 | Signal format and channel | Clarified: CPOS API, signals from CSIG via POST /v1/signals |
| 7 | Concrete values for all risk parameters | placeholders in the table |
| 8 | Position model | Clarified: one position per symbol, topping up possible |
| 9 | Buy the remainder of a partially filled buy order? | no |
| 10 | Default order type `MARKET` or `LIMIT_IOC`? What does `time_in_force_sec` do with IOC? | `LIMIT_IOC` |
| 11 | What exactly does `DUPLICATE_CLIENT_ORDER_ID` mean, and how do `PENDING` and `SUBMITTED` differ? | same ID with different content; PENDING = not yet sent to the exchange |
| 12 | Which channel should alerts use? | open |
