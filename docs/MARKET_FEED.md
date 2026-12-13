# Updating market prices and completed-candle decisions

The overview now has a Market prices panel backed by `GET /api/quotes`. The API process polls the configured provider in the background, independently of research and trading workers. Browsers read that shared snapshot every five seconds, without creating another provider poll per viewer. The server polls every ten seconds after a refresh completes, limits concurrency to four requests, times out each request after twelve seconds, and shows the first twelve configured instruments by default.

Optional `.env` settings:

```dotenv
PROJECT_INVEST_MARKET_QUOTE_REFRESH_SECONDS=10
PROJECT_INVEST_MARKET_QUOTE_MAX_SYMBOLS=12
```

The API must remain running. The stock launcher uses Yahoo and the crypto launcher uses public Binance spot data. Restart the old launcher after updating, then open the overview. The quote panel also works in API-only mode; that does not secretly start trading workers.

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
