<!-- Export of the Claude Doc "Risiko- und Stop-Konzept v0.1" (original: https://claude.ai/artifact/RFBS6UUXAQMyYrWwn3yfq6), as of 2026-12-09. From now on the file in the repo is the maintained version. -->

> English translation of [`docs/risikokonzept.md`](../docs/risikokonzept.md). The German original is authoritative. Decimal commas have been converted to decimal points.

# CPMS Concept Risk Management and Trailing Stops v0.1

2026-12-06 · Rainer Feike

## Purpose and overview

In a falling market CPMS buys up to four times less than in a rising market, in a strong downtrend not at all, and keeps stops tighter the weaker the BTC trend is. This document replaces the placeholders for order size and trailing stop in the [CPMS functional specification v0.1](https://claude.ai/artifact/E4iUAKdyC6TABUSJRaQUHG) (see also [functional_spec.md](functional_spec.md)) with formulas and starting values. All other rules of the functional specification (check order, order lifecycle, balance reconciliation) apply unchanged.

The mechanism consists of four building blocks, recomputed hourly or on every quote:

1.  **Market trend T** from the BTC price history, a number between −1 (strong downtrend) and +1 (strong uptrend), hourly.

2.  **Volatility S** per coin, the typical price movement over 12 hours, hourly.

3.  **Position size** = risk budget × trend factor ÷ stop distance, at purchase.

4.  **Stop** = high − multiplier × S, where the multiplier decreases with profit and depends on the trend, on every quote.

The trading horizon of 6 to 18 hours determines the time base: trend and volatility are computed from hourly values; CPMS checks the stops on every minute quote. Assumptions are marked as such; all numbers are starting values for a backtest, not verified optima.

## Data basis and quote frequency

Quotes come from Binance. A separate fetch process gets bid and ask against USDC every minute and writes them into a PostgreSQL database. It runs separately from CPMS and is started via Unix cron. CPMS only reads quotes from this database. Fetching, tables and operations are described in the functional specification. This section only covers what risk and stops need from it.

| Purpose                                        | Frequency                                                              | Source          |
|------------------------------------------------|------------------------------------------------------------------------|-----------------|
| Trend T (BTC), volatility S (per coin)         | 1 value per hour, formed from the minute values, history ≥ 30 days     | quotes database |
| Stop check, high, purchase price, RISK_OFF     | every minute value                                                     | quotes database |

**Quote source and trading venue are identical.** Stops are triggered on Binance quotes and sold on Binance. This removes the mismatch between Coinbase quote and Binance fill price. What remains is the slippage between the bid read and the fill price of the MARKET order. This is covered by the cost markup c. CPMS continues to log trigger price and fill price in order to verify c in operation.

**Stop check at one-minute cadence.** If a stop is only checked at fixed points in time, the sale is on average about 0.58 × σ × √Δt below the stop. This is the correction by Broadie, Glasserman and Kou for discretely monitored barriers. For ETH with σ ≈ 0.8 % per hour, that is on average 0.06 % with per-minute checks. So that CPMS sees new minute values without much delay, it polls the database for new rows every 10 s. Alternatively the fetch process announces new quotes via PostgreSQL NOTIFY.

**Restart of CPMS.** Since fetching keeps running independently, the quote series has no gap after a deployment. At startup CPMS processes all minute values since its last processed quote in order. In doing so it updates high and stop for every open position. If a stop was breached in the meantime, CPMS sells immediately at the current price. Only then does it accept new signals.

**Fetch outage.** If the most recent quote in the database is older than max_price_age (2 min according to the functional specification), the rule of the functional specification applies: no buying, no trailing or triggering of stops, alert.

**Forming the hourly series.** For each full hour, the mid price (bid + ask) / 2 of the last minute value of that hour counts as the close. Missing values are not interpolated. If more than 2 hourly values are missing in the last 24 hours, T counts as unknown and CPMS does not buy (fail closed). Volatility is computed from the returns of the hourly closes. A measure from hourly high and low (Parkinson estimator) would be a possible later refinement.

## Market trend T from BTC

T is a weighted average of three BTC price movements over 12 hours, 2 days and 7 days, each measured in units of BTC volatility. Normalizing by volatility makes +3 % in a calm week count more than +3 % in a hectic one. The three windows cover the trading horizon (12 h) and the broader market (2 and 7 days).

**Step 1, smoothed price.** P̃ is the exponentially smoothed BTC hourly price (EMA over 3 hours), so that a single outlier hour does not flip the trend.

**Step 2, normalized movement per window k** (in hours), with σ_BTC = hourly BTC volatility from the next section:

``` latex
z_k = \frac{\ln\left(\tilde P_t / \tilde P_{t-k}\right)}{\sigma_{BTC} \cdot \sqrt{k}}, \qquad k \in \{12,\ 48,\ 168\}
```

**Step 3, combining.** tanh limits each component to −1 to +1 so that a single extreme value does not dominate:

``` latex
T = 0.45 \cdot \tanh\!\left(\tfrac{z_{12}}{2}\right) + 0.35 \cdot \tanh\!\left(\tfrac{z_{48}}{2}\right) + 0.20 \cdot \tanh\!\left(\tfrac{z_{168}}{2}\right)
```

T is recomputed hourly after the hourly price arrives and stored with a timestamp so that every buy and stop decision remains traceable. Reading aid: a movement of 2 σ in all three windows gives T ≈ 0.76.

| T             | Classification | Example                                               |
|---------------|----------------|-------------------------------------------------------|
| ≥ +0.3        | uptrend        | BTC +4 % in 12 h and +6 % in 2 days in a calm market  |
| −0.3 to +0.3  | sideways       | mixed windows                                         |
| ≤ −0.3        | downtrend      | BTC −3 % in 12 h and −5 % in 2 days                   |

The classification is used for display and the exposure limits. Position size and stops use T continuously, so that a small change in T does not cause a jump in order size.

**Emergency brake RISK_OFF.** A crash develops faster than the hourly trend. CPMS therefore checks two conditions on every minute quote. If one applies, RISK_OFF holds for at least 6 hours: no buys, all stops are pulled to the tightest distance (see stop section).

- BTC falls by more than 3 × σ_BTC within the last 60 minutes (with σ_BTC = 0.5 % that is more than 1.5 %).

- BTC is more than 2.5 × σ_BTC × √24 below its 24-hour high (with σ_BTC = 0.5 % that is more than 6.1 %).

RISK_OFF ends after 6 hours at the earliest and only if neither condition applies any longer.

**Assumption:** only the BTC trend counts, not the coin's own trend. An additional coin trend is possible as an extension (open question 6).

**BTC as a trading coin.** BTC is the trend source and tradable at the same time. For a BTC signal, T is therefore also the coin's own trend; position size and stops react most directly to the market there. BTC positions are subject to the same formulas and limits as any other coin.

## Volatility S per coin

S is the typical price movement of a coin over 12 hours, the middle of the trading horizon. All stop distances are given in multiples of S so that the same parameter set fits BTC, ETH and SOL.

**Hourly volatility** as an exponentially weighted average of the squared hourly returns r_t = ln(P_t / P\_{t−1}), half-life 24 hours (λ = 0.5^(1/24) ≈ 0.9715). Initialized with the sample variance of the first 7 days.

``` latex
\sigma_t^2 = \lambda \cdot \sigma_{t-1}^2 + (1-\lambda) \cdot r_t^2
```

**Floor.** In very calm phases σ would become so small that stops are triggered by normal noise. Therefore at least 70 % of the median of the last 30 days (σ_ref) applies:

``` latex
\sigma_{eff} = \max\left(\sigma_t,\ 0.7 \cdot \sigma_{ref}\right), \qquad S = \sigma_{eff} \cdot \sqrt{12}
```

A ceiling is not needed: if volatility rises, stops get wider and positions therefore automatically smaller (next section).

**Order of magnitude (assumption from experience; measure from our own price history before starting):**

| Coin | σ per hour, calm market     | S (12 h)      |
|------|-----------------------------|---------------|
| BTC  | 0.4 to 0.6 %                | 1.4 to 2.1 %  |
| ETH  | 0.6 to 0.9 %                | 2.1 to 3.1 %  |
| SOL  | 0.8 to 1.3 %                | 2.8 to 4.5 %  |

σ_BTC from this calculation is also the normalization for the market trend T. To start, CPMS needs at least 30 days of hourly quotes in the quotes database (open question 9).

## Position size

The order size follows from the amount CPMS is willing to lose at most when the initial stop is triggered. This risk budget is scaled with the trend: in a rising market up to the full budget, in a falling market down to a quarter. In a strong downtrend (T ≤ −0.6) CPMS opens no positions. Because the stop distance depends on volatility, CPMS automatically buys less of restless coins.

**Trend factor** for the risk budget:

``` latex
f_T = \begin{cases} 0 & T \le -0.6 \\ \min\left(1,\ \max\left(0.25,\ 0.6 + 0.6 \cdot T\right)\right) & T > -0.6 \end{cases}
```

| T   | −0.6 and below    | −0.58 | −0.3 | 0    | +0.3 | +0.67 and above   |
|-----|-------------------|-------|------|------|------|-------------------|
| f_T | 0 (no buy)        | 0.25  | 0.42 | 0.60 | 0.78 | 1.00              |

**Order size** in USDC, with r_base = risk per trade as a percentage of equity, d_init = initial stop distance from the stop section and c = cost markup for fees and slippage on the sale:

``` latex
G = \frac{r_{base} \cdot Equity \cdot f_T}{d_{init} + c}
```

Then the limits apply in this order; the minimum wins:

1.  Holding of the coin after the buy ≤ max_position_pct × equity (30 %, requirement; replaces the placeholder 25 % for exposure per asset in the functional specification).

2.  G ≤ size_hint_usdc of the signal source, if supplied.

3.  G ≤ remaining headroom from the exposure limits (checks 7 and 8 in the functional specification, total limit trend-dependent, see portfolio section).

4.  G ≤ free USDC minus reserve.

5.  If G is then below min_order_usdc, the signal is rejected rather than bought at a reduced size.

In the RISK_OFF state, f_T is also 0; nothing is bought. This approach replaces default_order_usdc from the functional specification.

**Worked example ETH.** Starting capital 5,000 USDC, r_base = 0.5 % (budget 25 USDC), S = 2.77 % (σ = 0.8 % per hour), k_init = 1.2, c = 0.3 %.

| Market        | T    | f_T  | d_init | Order size G | Loss at stop     |
|---------------|------|------|--------|--------------|------------------|
| Up            | +0.4 | 0.84 | 3.59 % | 540 USDC     | 21 USDC          |
| Sideways      | 0    | 0.60 | 3.32 % | 414 USDC     | 15 USDC          |
| Down          | −0.5 | 0.30 | 2.99 % | 228 USDC     | 7.50 USDC        |
| Strongly down | −0.7 | 0    | –      | no buy       | –                |

The loss risk drops to a third from rising to falling market. The order size drops somewhat less (factor 2.4) because the stop sits tighter in a falling market and therefore allows more units per unit of risk.

**Conflict with the functional specification:** the placeholder max_order_usdc = 500 USDC would cap the example in a rising market and flatten the trend effect. Proposal: set max_order_usdc significantly higher as a purely technical upper limit and control the size via max_position_pct.

## Initial stop and trailing stop

The stop distance is a multiple of S. The multiple decreases as profit grows and is stretched or compressed by the trend: wider in an uptrend so that normal pullbacks do not end the position, tighter in a downtrend so that losses and given-back profits stay small. These rules replace the fixed percentages in the section "Trailing stop and sale" of the functional specification. Triggering, sale and storage remain as described there.

**Trend multiplier** for the stop distance, 0.8 at T = −1 to 1.2 at T = +1:

``` latex
m_T = 1 + 0.2 \cdot T
```

**Initial stop** at the first fill, with entry price E and k_init = 1.2:

``` latex
d_{init} = \min\left(8\,\%,\ \max\left(1.5\,\%,\ k_{init} \cdot m_T \cdot S\right)\right), \qquad Stop_0 = E \cdot (1 - d_{init})
```

The floor of 1.5 % keeps the stop outside spread, fees and slippage on the sale. The ceiling of 8 % limits the damage from price gaps.

**Trailing** on every new minute quote. H is the highest bid since opening, g the profit reached so far in units of S:

``` latex
g = \frac{\ln(H / E)}{S}, \qquad Stop_t = \max\left(Stop_{t-1},\ H \cdot \left(1 - k(g) \cdot m_T \cdot S\right)\right)
```

| Profit reached g    | k(g) | Purpose                        |
|---------------------|------|--------------------------------|
| below 0.5 S         | 1.2  | give the position room         |
| 0.5 to 1 S          | 1.0  | break-even protection kicks in |
| 1 to 1.5 S          | 0.7  | lock in profit                 |
| from 1.5 S          | 0.5  | trail profit closely           |

m_T and S are updated hourly and take effect immediately on all open positions. If the market turns, the stop thus moves closer to the price. If volatility rises, the distance would grow, but the stop never falls; it simply stays where it is.

**Break-even.** As soon as g ≥ 0.5 (for ETH about +1.4 %), the stop is at least at E × (1 + buy and sell fee + 0.1 %). With a 0.075 % fee per side (paid in BNB) that is E × 1.0025.

**Profit lock.** As soon as the peak price is at least 1 % above the entry price (profit_lock_at), the stop keeps at least half of the peak profit: Stop ≥ E × (1 + 0.5 × (H / E − 1)). The highest of the calculated stops always applies. An exit there is called TRAILING_STOP.

**RISK_OFF.** When the emergency brake triggers, k = 0.5 and m_T = 0.8 are set for all positions, i.e. a distance of 0.4 S to the current bid, as long as RISK_OFF applies. An immediate sale of all positions is not planned.

**Time stop**, derived from the 6 to 18 hour horizon:

- After 18 hours: if g is below 0.5, sell. The signal's idea has not been confirmed within the horizon.

- After 36 hours: sell regardless of profit.

**Triggering.** As in the functional specification: bid ≤ stop leads to MARKET SELL via CEXE. Assumption: triggered on the first minute quote with bid ≤ stop that passes the plausibility check of the functional specification (bid ≤ price ≤ ask, spread below max_spread_pct). Confirmation by a second quote would cost a full minute at one-minute cadence.

**Worked example ETH** (continued, uptrend T = +0.4, m_T = 1.08, E = 3,000 USDC, S = 2.77 %, fee 0.075 % per side in BNB):

| Event                        | High H       | g    | Distance | Stop                      |
|------------------------------|--------------|------|----------|---------------------------|
| Buy                          | 3,000        | 0    | 3.59 %   | 2,892                     |
| ETH rises by 2 %             | 3,060        | 0.72 | 2.99 %   | 3,030 (profit lock)       |
| ETH rises by 4 %             | 3,120        | 1.42 | 2.09 %   | 3,060 (profit lock)       |
| T falls to −0.5 (m_T = 0.9)  | 3,120        | 1.42 | 1.75 %   | 3,065                     |
| ETH falls to 3,060           | 3,120        | 1.42 | 1.75 %   | 3,065, sale triggered     |

The sale locks in about 2.2 % before and around 2.0 % after fees, around 11 USDC on a 540 USDC stake. That is within the target corridor of 30 to 300 bps.

## One position per coin: topping up and liquidating

CPMS holds exactly one position per coin. A further buy signal for a coin with an open position tops it up. A SHORT signal liquidates the position completely. There is no short selling.

**Topping up.** Buying more is allowed as long as the coin's holding afterwards is at most 30 % of equity (max_position_pct, requirement). There is no fixed maximum number of top-ups. Like a new buy, each top-up risks at most the risk budget r_base × equity × f_T. The combined loss risk of all positions remains limited by max_open_risk_pct (2 % of equity). If the holding is already at the limit, the signal is rejected with reason ASSET_LIMIT.

1.  New stop: Stop_new = max(Stop_old, P_buy × (1 − d_init)). So the stop never falls when topping up either.

2.  Size of the top-up as for a new buy, but with the actual distance to the new stop, at least d_min = 1.5 %: G_add = r_base × equity × f_T / (max(d_min, 1 − Stop_new / P_buy) + c).

3.  Then the limits apply to the whole position: holding per coin at most 30 % of equity and the open loss risk of the portfolio. G_add is reduced until all limits are respected.

4.  Entry price E becomes the weighted average including fees. From now on g refers to this average; H continues.

5.  A top-up is only bought if the stop then fits at the new break-even: E_new × 1.0025 must be at least 0.3 % below the bid (topup_min_gap). The stop is then set at least there. Otherwise the signal is rejected, externally with RISK_BUDGET, internally with TOPUP_BREAKEVEN.

6.  The time stops count from the last top-up. On top-up the position takes over the currently valid parameter version.

**Example.** ETH position 540 USDC at 3,000, stop at 3,030 due to the profit lock. New signal at 3,060 with T = +0.4. The distance to the stop is 1.0 %, the calculation uses the minimum distance of 1.5 %. Arithmetically that would be around 1,170 USDC. The holding limit of 30 % (1,500 USDC), however, only allows around 950 USDC. New entry price around 3,038, new break-even around 3,046. That is more than 0.3 % below 3,060, so the top-up is allowed and the stop rises to 3,046.

**SHORT signal.** The position is fully liquidated via MARKET SELL through CEXE, regardless of trend, profit and stop. The flow is the same as for a triggered stop. A SHORT signal for a coin without a position is logged and ignored. A SHORT takes precedence over concurrently running top-up signals for the same coin.

**Dust limit.** Binance does not accept orders below a minimum value. Remainders below that cannot be sold via CEXE. Assumption until clarified in the functional specification: 5 USDC minimum value for USDC pairs, plus the quantity increment per coin. CPMS sets dust_limit = max(exchange minimum, min_order_usdc), starting value 10 USDC, and observes four rules:

1.  Buy and top-up only if G is at least dust_limit after all limits. Smaller results are rejected, not rounded up.

2.  Always sell the whole quantity, rounded down to the quantity increment. There are no partial sales that would leave a remainder below dust_limit.

3.  What is left afterwards is dust. It counts neither as a position nor as exposure and is carried as tolerance in the balance reconciliation. On the next buy of the same coin, CPMS adds the dust to the new position, which makes it sellable again.

4.  If the value of an open position falls below dust_limit, it can no longer be sold. CPMS marks it as DUST and issues a notice. With order sizes from around 200 USDC this only happens after a price loss of more than 95 %.

## Quality gate against bull traps

Before every buy and top-up, CPMS checks four characteristics of a bull trap. If one triggers, the signal is rejected with reason BULL_TRAP and a sub-reason and is not bought. Without volume, the gate relies only on minute quotes and the spread between bid and ask. The spread replaces volume as an indicator of thin markets.

A bull trap is a price rise, usually a breakout above a high, that is not supported by the market and quickly reverses. It can only be identified with certainty afterwards. The gate therefore filters out the situations in which a rise fails particularly often. All quantities refer to the purchased coin, with its hourly volatility σ and S = σ × √12.

| Check                  | Sub-reason      | Rule                                                                                                             | Starting value                 | Example ETH, σ = 0.8 %                  |
|------------------------|-----------------|------------------------------------------------------------------------------------------------------------------|--------------------------------|-----------------------------------------|
| Overextension          | OVEREXTENDED    | Price is more than x × σ × √24 above its 24-hour EMA                                                             | x = 2.0; for T \< −0.3 x = 1.5 | more than 7.8 % or 5.9 % above EMA      |
| Failed breakout        | FAILED_BREAKOUT | Price exceeded the high of the preceding 22 hours within the last 2 h and is now more than 0.3 S below it        | 2 h / 0.3 S                    | breakout above 3,100, now below 3,074   |
| Rise without market    | ISOLATED_SPIKE  | Coin rises by more than 2.5 σ in 60 min, BTC does not in the same period                                         | 2.5 σ                          | ETH +2 % in one hour with BTC ± 0       |
| Thin order book        | THIN_BOOK       | Spread is above 3 times its 24-hour median                                                                       | factor 3                       | spread 0.03 % instead of usual 0.01 %   |

For BTC signals the "rise without market" check is skipped because BTC itself is the market. In a downtrend, overextension is checked more strictly because recoveries fail more often there.

**Place in the risk check.** The gate runs after the price check (age, plausibility) and before the size calculation. For this the functional specification needs the rejection reason BULL_TRAP with the four sub-reasons. SHORT signals do not go through the gate.

**Measuring effectiveness.** In the backtest, rejected signals are replayed like bought ones. A signal counts as a trap if it would have reached the initial stop within 6 hours before making +0.5 S profit. The gate is useful if there are significantly more traps among the rejected signals than among the bought ones. If it rejects more than 30 % of all signals, CPMS issues a notice because it then also filters out good signals. The overextension threshold x is included in the recalibration.

## Return target and hit rate

The target is 3 to 5 trades per day with 30 to 300 bps return after fees per trade. The stop parameters are tuned for this: initial stop at 1.2 S, break-even already from 0.5 S profit, tight profit steps down to 0.5 S. Wide stops would give back profits of this size too often.

Winners are thus smaller than a full loss at the initial stop. The system therefore needs a high hit rate. With average win W and average loss L, both after fees, the break-even point is:

``` latex
p^{*} = \frac{L}{W + L}
```

| Avg. win W | Required hit rate with full stop loss L = 3.6 %       | with avg. loss L = 2.0 % |
|------------|-------------------------------------------------------|--------------------------|
| 50 bps     | 88 %                                                  | 80 %                     |
| 100 bps    | 78 %                                                  | 67 %                     |
| 200 bps    | 64 %                                                  | 50 %                     |

L = 3.6 % is the full initial stop for ETH in a sideways market plus costs. Many losers end earlier, via time stop or an already trailed stop. Whether the average loss is close to 2 % must be shown by the backtest. It therefore has to report hit rate, average win and average loss separately. The most important lever is k_init: tighter lowers the required hit rate but is triggered more often by normal noise. In the backtest, k_init is therefore varied between 1.0 and 1.5.

**Order of magnitude.** With 4 trades per day, avg. 400 USDC stake and avg. 100 bps net on the winning trades, the result is about 16 USDC per day before losses, around 0.3 % of 5,000 USDC. With 6 to 18 hours holding time, on average about 2 positions are open at the same time. max_open_positions = 5 and the 30-minute cooldown from the functional specification fit this.

## Portfolio limits and kill switch

BTC, ETH and SOL move almost in lockstep during market shocks. The per-trade limits are therefore not enough; CPMS additionally limits the combined risk of all open positions. These limits complement the risk check in the functional specification.

| Limit                           | Rule                                                                        | Starting value                                 | Effect when breached                                                              |
|---------------------------------|-----------------------------------------------------------------------------|------------------------------------------------|-----------------------------------------------------------------------------------|
| Total exposure, trend-dependent | max_total_exposure_pct = 60 % + 30 % × T, limited to 30 to 80 %             | 30 % (T ≤ −1), 60 % (T = 0), 80 % (T ≥ +0.67)  | reject or reduce buy; replaces the fixed placeholder 80 %                         |
| Open loss risk                  | Sum over all positions of quantity × max(0, entry − stop) plus costs        | at most 2 % of equity                          | reject or reduce buy                                                              |
| Daily loss                      | realized plus unrealized since 00:00 UTC                                    | 3 % of equity (as in functional specification) | no buys until the day changes                                                     |
| Loss streak                     | consecutive sales with a loss                                               | 4                                              | no buys for 12 hours                                                              |
| Drawdown from equity high       | equity compared with the previous high                                      | −8 %                                           | halve r_base until a new high is reached                                          |
| Drawdown from equity high       | as above                                                                    | −15 %                                          | kill switch: no buys, stops keep running, release only by a human                 |

Positions under break-even protection contribute nothing to the open loss risk. This is intended: winners protect themselves and make room for new signals.

**BNB only for fees.** BNB is not traded. CPMS holds a small BNB balance from which Binance pays the trading fees at a 25 % discount (0.075 % instead of 0.1 % per side, [Binance FAQ](https://www.binance.com/en/support/faq/115000583311)). Three rules follow from this:

- Fees are converted to USDC at the BNB price at fill time and booked into entry price and result. For this the quotes database must also carry BNB-USDC.

- If the BNB balance is insufficient, Binance deducts the fee from the traded coin or from USDC. Then quantities and bookings no longer match. CPMS therefore issues a notice when the BNB balance falls below the equivalent of 10 USDC. BNB is topped up by hand. At 5 trades per day and 500 USDC per order that covers just under 4 weeks of fees (around 0.40 USDC per day).

- BNB does not count towards the exposure limits and is not managed with stops. Its balance should not exceed 1 % of equity so that the price risk stays negligible.

## Recalibration every 48 hours

Every 48 hours a backtest re-evaluates the stop and entry parameters on the signals of the last 30 days. A new setting is only adopted if it is demonstrably better on the most recent 7 days. Only a small number of parameters is recalibrated, within fixed limits, so that the system does not adapt to random patterns of a few days.

**Data basis of the backtest.** The buy signals come from outside, so the signal history is the basis. CPMS stores every signal, including rejected ones. The backtest replays all signals of the last 30 days on the minute quotes, including top-ups and SHORT liquidations. At 3 to 5 signals per day that is 90 to 150 trades. The 48 hours since the last recalibration alone, i.e. about 8 trades, would be too few for a decision. By also replaying rejected signals it is additionally possible to check whether the trend block at T ≤ −0.6 avoided losses or prevented profits.

**Simulation.** Computed with minute quotes: buy at the ask, stops and sales on the bid, 0.075 % fee per side (in BNB), plus slippage. Trend T and volatility S are computed at each point in time only from data available at that time, without look-ahead.

| Parameter                                         | Starting value | Allowed range     | Maximum change per run   |
|---------------------------------------------------|----------------|-------------------|--------------------------|
| k_init                                            | 1.2            | 1.0 to 1.6        | ± 0.1                    |
| Scaling of the steps k(g) (all steps × factor)    | 1.0            | 0.7 to 1.3        | ± 0.1                    |
| breakeven_at_g                                    | 0.5 S          | 0.3 to 1.0 S      | ± 0.1 S                  |
| time_stop_soft                                    | 18 h           | 12 to 24 h        | ± 2 h                    |
| Trend block (T threshold without buys)            | −0.6           | −0.8 to −0.4      | ± 0.1                    |
| Bull trap: overextension threshold x              | 2.0            | 1.5 to 3.0        | ± 0.25                   |

Not recalibrated automatically are r_base, all portfolio limits, kill switch and RISK_OFF, because they limit the loss risk and should not be optimized for return. Trend windows, weights and volatility half-life are structural parameters. They are reviewed by hand quarterly.

**Flow per run**

1.  Define windows: signals of the last 30 days, of which the most recent 7 days form the validation window.

2.  On the older 23 days, compute a grid of all allowed combinations. Objective: sum of net results minus half the maximum drawdown.

3.  Do not choose the best single point but the middle of the best plateau, i.e. the median of the best 10 % of combinations. This makes the result insensitive to lucky hits.

4.  Compare candidate and current setting on the validation window. Adopt only if the candidate performs at least 10 % better there and at least 60 trades exist in the overall window. Otherwise the current setting remains.

5.  Limit changes to the maximum values per run and store the new setting with version number and start of validity.

**Operations.** Like quote fetching, the recalibration runs as a separate process via cron and writes the result to the database. CPMS loads a new setting on the next signal. Open positions keep the setting they were opened with, so that stops do not suddenly jump. If a run fails, the old setting stays valid and CPMS raises an alert. Every run logs hit rate, average win, average loss and result for the old and new setting.

**Start-up phase.** As long as there are fewer than 60 signals, CPMS runs with the starting values. If the signal sources deliver historical signals, recalibration can start immediately (open question 12).

**Required history.** The backtest needs minute quotes for the 30-day signal window. Add 30 days of lead time for the volatility median σ_ref of the oldest signal and 36 hours of trailing time for the hard time stop. That is around 62 days. Proposal: keep minute quotes permanently, load 180 days of Binance minute candles on first start, but at least 90 days. 180 days also allow a one-off check of the starting values. With 3 coins that is around 1.6 million rows per year, uncritical for PostgreSQL.

## Parameters and starting values

All values are configurable and should be checked by backtest on at least 6 months of hourly quotes before live operation.

| Parameter                                 | Meaning                                                         | Starting value                                                  |
|-------------------------------------------|-----------------------------------------------------------------|-----------------------------------------------------------------|
| trend_windows_h                           | windows for T                                                   | 12 / 48 / 168 h                                                 |
| trend_weights                             | weights of the windows                                          | 0.45 / 0.35 / 0.20                                              |
| trend_smoothing_h                         | EMA on BTC price before the trend computation                   | 3 h                                                             |
| trend_tanh_scale                          | divisor in tanh(z / x)                                          | 2                                                               |
| vol_halflife_h                            | half-life of volatility                                         | 24 h                                                            |
| vol_floor_factor                          | floor relative to the 30-day median                             | 0.7                                                             |
| vol_horizon_h                             | horizon for S                                                   | 12 h                                                            |
| r_base                                    | risk per trade                                                  | 0.5 % of equity (25 USDC at 5,000 USDC starting capital)        |
| f_T                                       | trend factor size                                               | 0 at T ≤ −0.6, otherwise 0.6 + 0.6 × T, limited to 0.25 to 1.0  |
| cost_buffer c                             | fees and slippage on exit                                       | 0.3 %                                                           |
| max_position_pct                          | maximum size per position                                       | 30 % of equity as holding per coin (requirement)                |
| m_T                                       | trend multiplier stop                                           | 1 + 0.2 × T                                                     |
| k_init                                    | initial stop in S                                               | 1.2 (backtest 1.0 to 1.5)                                       |
| d_min / d_max                             | limits of the initial stop                                      | 1.5 % / 8 %                                                     |
| k(g) steps                                | distance per profit step                                        | 1.2 / 1.0 / 0.7 / 0.5 at g \< 0.5 / 0.5–1 / 1–1.5 / ≥ 1.5       |
| breakeven_at_g                            | break-even from profit                                          | 0.5 S                                                           |
| profit_lock_at / profit_lock_keep         | profit lock from peak profit / share kept                       | 1 % / 50 %                                                      |
| topup_require_breakeven / topup_min_gap   | top-up only with stop at break-even / minimum distance to bid   | yes / 0.3 %                                                     |
| breakeven_buffer                          | markup above fees                                               | 0.1 %                                                           |
| time_stop_soft                            | exit if g \< 0.5                                                | 18 h                                                            |
| time_stop_hard                            | exit regardless of profit                                       | 36 h                                                            |
| stop_confirm                              | confirmation of the trigger                                     | none, only plausibility check                                   |
| risk_off_1h                               | BTC drop in 60 min                                              | 3 σ_BTC                                                         |
| risk_off_dd24                             | BTC below 24 h high                                             | 2.5 σ_BTC × √24                                                 |
| risk_off_min_h                            | minimum duration RISK_OFF                                       | 6 h                                                             |
| risk_off_stop                             | stop distance in RISK_OFF                                       | 0.4 S                                                           |
| max_open_risk_pct                         | total open loss risk                                            | 2 % of equity                                                   |
| max_total_exposure_pct                    | total exposure                                                  | 60 % + 30 % × T, 30 to 80 %                                     |
| loss_streak / pause                       | loss streak and pause                                           | 4 / 12 h                                                        |
| dd_reduce / dd_kill                       | drawdown from equity high                                       | −8 % / −15 %                                                    |
| max_price_age                             | maximum age of the minute quote for buys and stops              | 120 s (as in functional specification)                          |
| dust_limit                                | minimum value for buy, top-up and sellable position             | max(exchange minimum, 10 USDC)                                  |
| trap_overext_x                            | bull trap: overextension above 24 h EMA in σ × √24              | 2.0; at T \< −0.3: 1.5                                          |
| trap_breakout_window / trap_breakout_fail | bull trap: breakout window and fall back below the old high     | 2 h / 0.3 S                                                     |
| trap_spike_sigma                          | bull trap: rise in 60 min without BTC                           | 2.5 σ                                                           |
| trap_spread_factor                        | bull trap: spread relative to the 24 h median                   | 3                                                               |

## Open questions and assumptions

Questions 1 to 5 are clarified. Most urgent now is question 11, because return target and stop distances must fit together.

| No. | Question | Assumption in this document |
|-----|----------|-----------------------------|
| 1   | Where do the quotes come from and at what interval? | Clarified: every minute bid and ask against USDC from Binance, via cron process into PostgreSQL |
| 2   | Mismatch between Coinbase quote and Binance fill price | Clarified: no longer applies, quotes come from Binance |
| 3   | How large is equity at the start, and does a risk of 0.5 % per trade fit? | Clarified: 5,000 USDC starting capital. Assumption: 0.5 % risk per trade (25 USDC) |
| 4   | Should RISK_OFF sell open positions immediately or only tighten the stops? | Clarified: only tighten stops (0.4 S), no immediate sale |
| 5   | Should CPMS still buy with a quarter in a strong downtrend (T ≤ −0.6) or not at all? | Clarified: no new positions at T ≤ −0.6 |
| 6   | Should the coin's own trend influence the size in addition to the BTC trend? | no, only BTC |
| 7   | Are the time stops of 18 h (without progress) and 36 h (hard) right? Do signal sources provide their own price targets or exits? | yes; no external price targets |
| 8   | May max_order_usdc from the functional specification become a technical upper limit so that the trend-dependent size takes effect? | yes, control via max_position_pct |
| 9   | How much history does the fetch process load on first start? At least 90 days of minute values are needed for recalibration and lead time; 180 days are recommended for checking the starting values. | 180 days of Binance minute candles (prices only, no bid and ask; spread is approximated), then keep permanently |
| 10  | Trigger the stop immediately on the first quote below the stop or with confirmation by a second quote? | immediately on the first plausible minute quote |
| 11  | Do the 30 to 300 bps net per trade apply? Then the system needs a hit rate of about 65 to 80 % (section return target). Is a fixed take-profit additionally wanted, e.g. at 300 bps? | yes per trade; no fixed take-profit, the tight trailing stop protects from 0.5 S |
| 12  | Can the signal sources deliver their signals of the last weeks retroactively? Then recalibration can start immediately instead of after about 2 to 3 weeks of operation. | no, start with fixed starting values until 60 signals exist |
| 13  | Who tops up BNB when the balance falls below 10 USDC equivalent: a human or CPMS automatically by buying via CEXE? | Clarified: Rainer tops up himself, CPMS only issues a notice |
| 14  | Which limits apply to topping up? | Clarified: allowed up to 30 % of equity as holding per coin, with dust limit. Assumption: time stops from the last top-up |
| 15  | On suspicion of a bull trap, should CPMS only discard the signal, or wait 15 minutes and buy if the price holds? Waiting filters better but makes the entry more expensive and needs an exception from the maximum signal age (60 s). | Clarified: only discard, no waiting |

**Further assumptions:** fee 0.075 % per side, i.e. Binance standard 0.1 % with a 25 % discount by paying in BNB. VIP tiers or promotions for USDC pairs can be lower. One position per coin with topping up, SHORT liquidates fully. The volatility orders of magnitude are values from experience and will be replaced from our own history.
