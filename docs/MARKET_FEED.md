# Updating market prices and completed-candle decisions

The overview now has a Market prices panel backed by `GET /api/quotes`. The API process polls the configured provider in the background, independently of research and trading workers. Browsers read that shared snapshot every five seconds, without creating another provider poll per viewer. The server polls every ten seconds after a refresh completes, limits concurrency to four requests, times out each request after twelve seconds, and shows the first twelve configured instruments by default.

Optional `.env` settings:

```dotenv
PROJECT_INVEST_MARKET_QUOTE_REFRESH_SECONDS=10
PROJECT_INVEST_MARKET_QUOTE_MAX_SYMBOLS=12
```

The API must remain running. The stock launcher uses Yahoo and the crypto launcher uses public Binance spot data. Restart the old launcher after updating, then open the overview. The quote panel also works in API-only mode; that does not secretly start trading workers.

## Will it reach my price?

Run `run-crypto.cmd` and leave the terminal running. For each configured BTC, ETH and SOL spot pair the host automatically checks three events every five minutes, even with the browser closed. It predicts the final price relative to the reference trade and separately checks upper and lower barriers at distances cycling through 0.1%, 0.2% and 0.5%. The cards show fixed predictions made before each window. **Targets & results** includes the last scored close and the average squared error for up to 200 recent closes across model versions. No order is placed.

Select BTC, ETH or SOL in **Price history** and enter a USDT price. Choose **At the end** for the probability that the final trade is at or above the target versus below it. **Any time in the window** checks whether the high reached an upper target or the low reached a lower one, including reversals. A target equal to the latest trade is already reached only for an immediate touch check.

Choose a preset duration or **From / to**. Times use the browser's local timezone, with the start included and end excluded. Choose 1–120 whole minutes. Completed windows show actual Binance prices. Future windows must end within four hours to preserve enough disjoint historical observations. Historical comparisons use the current price as the reference, round the wait to the nearest minute and exclude movements during the wait from the crossing test. Settlement uses the exact selected times. A window already underway must finish before it can be checked.

### Five-minute direction check

For a five-minute close relative to the starting price the model groups observations by the preceding completed candle's direction. It adds 100 observations to each side to pull sparse estimates toward 50/50. A tie counts as above. Live corrections must beat both the unadjusted prediction and 50/50. The paired improvement over the unadjusted model must exceed two estimated standard errors. This is a noise guard, not a significance claim.

Run `python scripts/replay_targets.py --direction --start 2026-08-01` to compare against a constant 50/50 forecast. Every period includes 18,144 checks across the three pairs after a seven-day warmup. The immediately preceding outcome is withheld from calibration to allow settlement time. The replay uses candle opens. Live windows can start between candles.

| UTC dates in 2026 | Direction Brier | 50/50 Brier |
| --- | ---: | ---: |
| August 1–28 (previously unused) | 0.249789 | 0.250000 |
| September 1–28 | 0.250120 | 0.250000 |
| October 1–28 | 0.249852 | 0.250000 |
| November 1–28 | 0.249806 | 0.250000 |

These results are close to even odds. They do not establish a reliable directional advantage. The target crossing results below measure a different event.

### How live checks learn

The crypto host records automatic and manual forecasts in `target-checks.sqlite3` under its data root. It checks the window using [Binance spot candles](https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints) at one-second resolution, or one-minute resolution when both boundaries align to whole minutes. Only bars with trades count. Gaps, empty windows and exchange failures leave the result pending. The host resumes pending checks after a restart and skips missed forecast starts. Keep a manual result open to see the verified high, low and verdict, or query `GET /api/market/target-result?forecast_id=<UUID>`. Automatic cards use `GET /api/market/automatic-targets`.

Each combination of pair, time limit and direction learns separately. The first check in an overlapping group contributes to learning. Repeating the same target on the same reference trade returns the original forecast. The learner uses up to 200 prior completed checks. It compares outcomes to the original probabilities, then uses a regularized log-odds correction capped at ±0.2 (at most five percentage points). After 20 results it starts testing the correction without changing displayed odds. It uses the correction only when it has at least 10 completed comparisons and a lower average Brier score. It rechecks that condition for every forecast. These sample sizes and limits are design choices. The history is shared by the host and its phone viewer.

### Historical target crossing model

The starting price comes from a Binance spot trade at most 15 seconds old when recorded. If the display chart is using another exchange, the calculator requests a separate Binance quote. It requires seven days of completed Binance candles for the same pair, using five-minute bars for presets and one-minute bars for custom windows. Historical checks use non-overlapping UTC windows and compare their highs or lows with the percentage change needed from today's reference price.

The model compares the preceding hour with similar hours in the past. For five-minute targets it uses the [Parkinson range estimator](https://www.unive.it/web/fileadmin/user_upload/dipartimenti/DEC/doc/Pubblicazioni_scientifiche/working_papers/2010/WP_DSE_maillet_medecin_10_10.pdf#page=8) on each bar. It gives half the weight to the last 15 minutes and half to the preceding 45. This captures swings that reverse before the close. Longer horizons use the square root of the sum of squared open-to-close log returns across the preceding twelve bars. See [Andersen et al., Modeling and Forecasting Realized Volatility](https://www.nber.org/papers/w8160). Matches interpolate between adjacent bands spaced a factor of two apart. The model adds 20 observations at the smoothed weekly rate to limit the influence of small groups. The smoothing adds half a hit and half a miss to the historical counts.

Run `python scripts/replay_targets.py --five-only --start 2026-09-01` to compare the range model with the previous open-to-close model. Every five minutes after the initial week, it checks moves of ±0.1%, ±0.2% and ±0.5% on BTC, ETH and SOL against the next candle. Each period contains 108,864 correlated forecasts from 6,048 start times. These are base forecasts before live adjustments.

| UTC dates | Previous Brier | Five-minute range Brier |
| --- | ---: | ---: |
| Oct 1–28, 2026 (development) | 0.092731 | 0.091364 |
| Sep 1–28, 2026 (check) | 0.102650 | 0.101014 |
| Nov 1–28, 2026 (check) | 0.138225 | 0.136151 |

Run `python scripts/replay_targets.py --learning --start 2026-09-01` to isolate the effect of learning. Starting from an empty history, it issues one forecast in each direction every ten minutes, cycling through 0.1%, 0.2% and 0.5% distances. This leaves five minutes for settlement before the next check. It compares the displayed prediction, including any adjustment, to the unadjusted range model at exactly the same times. These candle-aligned tests use 18,144 forecasts per period. Actual user choices and mid-candle starts may yield different results.

| UTC dates | Base Brier | With learning |
| --- | ---: | ---: |
| Sep 1–28, 2026 | 0.100342 | 0.099774 |
| Oct 1–28, 2026 | 0.095398 | 0.094469 |
| Nov 1–28, 2026 | 0.134618 | 0.133849 |

**How this estimate performed** scores each window after the first 30 using only earlier observations. The Brier score averages the squared difference between the probability and the outcome, where a touch is 1 and a miss is 0. Lower scores indicate less error. The comparison uses the unweighted hit rate through each previous window. These checks start at candle boundaries. A live target can start between boundaries, and changing volatility can shift the odds. [Rolling forecast evaluation](https://otexts.com/fpptr/tscv.html) · [Gneiting and Raftery, Strictly Proper Scoring Rules](https://www.tandfonline.com/doi/abs/10.1198/016214506000001437)

Run `python scripts/replay_targets.py --start 2026-11-01` to check a separate 28-day period using public Binance data. Every six hours after the first week, the script tests moves of ±0.2% and ±0.5% across all four horizons using the preceding week of data. It reports errors by pair and horizon. The 4,032 forecasts share 84 start times, so the results are correlated.

The earlier replays below used the **previous open-to-close model** on all horizons. Each horizon covers 1,008 target checks per period. The first seven days of each period supplied the initial history.

| Horizon | Oct 1–28, 2026 simple rate | Oct model | Nov 1–28, 2026 simple rate | Nov model |
| --- | ---: | ---: | ---: | ---: |
| 5 minutes | 0.048135 | 0.047616 | 0.092756 | 0.092202 |
| 15 minutes | 0.104567 | 0.100271 | 0.150254 | 0.145689 |
| 30 minutes | 0.152122 | 0.147058 | 0.192118 | 0.184894 |
| 60 minutes | 0.190103 | 0.183150 | 0.208777 | 0.201232 |
| All horizons | 0.123732 | 0.119524 | 0.160976 | 0.156004 |

The largest reduction in mean squared probability error occurred at 60 minutes in both replays. The five-minute difference was small. These comparisons cover the sampled start times and target distances. Live performance can differ, especially for targets with very few historical touches.

## What the prices mean

- Yahoo: the chart response's regular-session price, currency, and market timestamp. Provider session metadata distinguishes open and closed sessions. These quotes may be delayed and are not an exchange tick-for-tick feed.
- Binance: the most recent public aggregate spot trade, including its exchange timestamp. Polling can miss intermediate trades; no exchange API key or order permission is used.
- Mock: explicitly unavailable as a live feed. No generated price is presented as a real quote.

The UI distinguishes recent quotes, provider delays, a closed session, and a disconnected feed. It preserves a last-known price on an error without replacing its market timestamp. A successful HTTP request does not make an old quote current. Future and regressing quote timestamps are rejected. Quotes older than two minutes during an open/unknown session are labeled delayed; even closed-session quotes are marked disconnected if refreshes stop. Watchlist truncation is disclosed.

The overview keeps one closing sample per active provider second, up to 301 per instrument. One-minute and five-minute selections use the server snapshot time and the elapsed time since receipt. A quiet or disconnected instrument can therefore have an empty recent window while its retained history remains visible under **All samples**.

For Binance pairs, the feed compares the aggregate trade ID across the poll and stream when resolving updates received in the same millisecond. `GET /api/quotes` exposes it as `aggregate_trade_id`. The stored-candle, feature and strategy routes accept slash-separated pairs such as `/api/market/BTC/USDT?interval=1m`. [Binance aggregate trade stream](https://developers.binance.com/docs/binance-spot-api-docs/web-socket-streams) and [REST aggregate trades](https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints).

These are display observations. They do not rewrite portfolio cash, history, fills or backtest candles. Paper decisions still require a completed candle, independent validation and risk approval. A genuine tick-by-tick equity service requires a suitable exchange/broker data subscription and adapter; neither a quote panel nor more frequent HTTP polling creates that entitlement or guarantees latency.

## Why the old stale message appeared

The earlier overview read saved observations rather than a separate quote feed. Ingestion could fall back to stored candles after a provider failure without exposing the failure in the decision reason. Outside market sessions, stocks also correctly stop producing fresh candles.

Now a restarted worker first verifies stored history with the provider. A verified completed candle stays cached only until the next interval can close. Forming bars are excluded from newly stored decision history. Fetch failures are retained as diagnostics and block fills even if cached prices otherwise appear recent. Closed-session messages differ from provider failures and missing completed bars; automatic checks continue retrying. Daily completion remains conservatively based on the configured interval duration, not a newly introduced full exchange-holiday calendar.

## Algorithm library and learning

The overview's expandable library explains twelve families and links to their sources: moving-average trend, RSI pullback, closing-price breakout, Bollinger reversion, MACD momentum, Donchian high/low channels, Aroon trend strength, Chaikin Money Flow, Rate of Change momentum, Commodity Channel Index trend, simple moving average crossover and two-horizon price momentum. Rules clearly identify project variants rather than claiming exact replicas of textbook systems.

The new Donchian seed buys a completed close above the previous 20-bar high and exits below the previous 10-bar low, excluding the current bar from both channels. It is long-only and uses the same stop, sizing, fee, validation and promotion controls as other candidates. CPU backtesting and CUDA's approximate exposure screening both recognize the family. The population reserves at least two additional slots beyond the catalog so saved/exploratory candidates can participate. Closed-outcome feedback applies to Donchian through the same bounded per-symbol/family mechanism; open and future outcomes do not count.

The RSI pullback implementation uses rolling simple-average RSI. Flat input now returns a neutral 50, and a valid RSI of zero is no longer treated as missing. This is not a switch to Wilder smoothing or a newly trained predictive model.

## Verification and limits

Regression coverage checks provider timestamps, missing/mock feeds, delayed/closed/disconnected states, reconnects, future/regressing timestamps, bounded concurrent refresh, clean feed shutdown, completed-bar caching, refresh failure recovery, Donchian entry/exit rules, CPU/GPU screening and closed-outcome feedback. Existing trading, accounting, runtime and queue tests remain in the full suite.

The Windows regression run passed 194 tests; Ruff, source compilation and whitespace validation passed. The existing Starlette/httpx deprecation warning remains. An unreferenced-definition scan found no further unreferenced, undecorated classes/functions in the current source/test scope; dynamic use means this is not proof that every possible code path is exercised.

Read-only live checks on 2026-11-17 returned Yahoo equity prices with a closed session and a Binance BTC trade timestamp less than a second old. A separate API preview showed advancing refresh timestamps and no browser console errors. Tests and preview used isolated storage; no real order or user-account mutation was performed. This verifies the observed responses and runtime paths, not continuous availability, strategy profitability or all future provider behavior.

Sources: [Yahoo exchanges and delays](https://help.yahoo.com/kb/finance/article-exchanges-data-delays-sln2310.html), [Binance public market endpoints](https://developers.binance.com/en/docs/catalog/core-trading-spot-trading/api/rest-api/market), [Donchian price channels](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/price-channels).
