# Changelog

All notable changes are documented here. This project follows a Keep a Changelog-style format and has not published a release yet.

## [Unreleased]

- CUDA research screens candidates with sufficient training history while CPU workers validate guaranteed catalog and learned seeds. Parallel crypto runs scale their population to the CPU allocation. Dashboard jobs inherit the host compute mode by default, and API process CPU telemetry now measures usage between samples.
- Added Rate of Change and Commodity Channel Index strategies to paper research, counterfactual learning and batched GPU screening. The library now covers 300 configurations across ten methods. Its dashboard filters by instrument and recorded validation outcome.

- Paper entry selection checks every validated candidate for a buy signal. Receipts report how many qualified, and a missing candle series on one pair allows other pairs to finish their checks.
- The terminal displays the assigned Cloudflare URL while registration is pending and releases viewer credentials when the connector registers. Connection errors identify a failed URL request, DNS lookup or outbound port.
- Reworked Market Atlas and strategy experiments for desktop and mobile. Downloads have their own interval, experiments suggest dates from stored observations, and completed runs can be compared side by side. Direct local page visits now use the launcher's sign-in.

- Added same-pair cross-checks for the latest Binance decision and confirmation candles, retained constituent bars on paper receipts, and verified frozen constituents during offline decision replay. Removed automatic source attribution for unlabeled market observations.
- Batched GPU strategy screens by family, reused channel and rolling statistics, and collected scores in a single device-to-host transfer. The terminal reports measured training-screen time.

- Fixed delayed evidence capture at candle boundaries and after a competing window settles. Candidate signal calculation releases the database writer for other workers. Evidence reads now check the decision identity and terminal outcome presence.
- Backtests reuse normalized parameters across each candidate's candle sequence. On the Windows host, five serial runs over 1,200 synthetic bars and eight families had a median of 305 ms before the change and 235 ms after it. The complete trades and metrics had the same digest. Reproduce the workload with `python scripts/benchmark_research.py` in the installed environment.

- The Windows crypto launcher now starts a live terminal panel, automatic CPU/CUDA selection, and a supervised read-only Cloudflare viewer in one command. Parallel research sends the shared candle history to each worker once per search.

- Expanded the strategy library to 240 executable configurations with persistent per-instrument research rotation, per-strategy validation results, entry confirmations and closed-trade ranking by strategy ID. The PC and phone dashboards include a strategy browser.

- Added Aroon trend strength and Chaikin Money Flow to research, CPU and CUDA screening, forward comparisons and paper selection. Validated family finalists can participate in selection even when they fall outside the overall top five.

- Paper trading checks the provider and completion time of cached bars. A failed confirmation refresh defers a buy. A failed primary refresh leaves pending decision evidence open for recovery.
- Automatic paper fills include candle provenance. Skipped and rejected orders expose a null fill price. Paper receipts show the observed reference and simulated execution price side by side.
- The advanced terminal uses the account currency, reports missing learning metrics as unavailable, and uses ledger realized P&L for paired fills. Yahoo history distinguishes missing volume from reported zero volume.
- Before the first research run, the paper worker reports an unevaluated HOLD with empty performance metrics and no suggested allocation. Sentiment-based adjustments use distinct measured outcomes closed by the start of the current cycle.

- Added a private-network HTTPS phone viewer, source-labeled crypto spot quote failover, paper fill receipts and a watch-only Bitcoin and Ethereum balance tracker.
- Revised the private invention disclosure with a reproducible restart and settlement example and pointers to the corresponding regression tests.

- The crypto host reports paper fills, skipped signals and data failures in its terminal. A provider failure for one pair allows the other pairs to be checked. The separate Cloudflare viewer shows the PC overview with read-only access and a session-specific password.
- Research forms now explain the required datasets and tailor the hypothesis to the chosen method. Experiment results summarize final-period performance and rejection reasons before the detailed record.
- Added a private invention disclosure draft with implementation references and outstanding inventorship and prior-art questions.

- Fixed advanced dashboard requests for slash-separated crypto pairs and stale responses after switching instruments. Recent-price windows now expire against server time and display single observations. Binance REST and stream quotes use the exchange aggregate trade ID to resolve same-millisecond arrivals.

- Preserve distinct paper balances that share an accounting timestamp. Interrupted local balance updates resume from a journal, and invalid accounting archives raise an error before a new update can overwrite them.
- The portfolio chart API includes a SHA-256 fingerprint of the full equity window so clients can detect changes to observations omitted from a compact chart.

- Portfolio equity and drawdown charts use capture time and retain the worst observed decline under a point budget. Inspect individual snapshots with the slider or request the typed chart API with conditional GET. Market price charts offer shorter time windows for both asset classes.

- Short histories with no independent validation window now yield zero validation trades. A missing validation report blocks paper entries and no longer contributes full-backtest trades to dashboard validation counts.
- Reuse unchanged elites within a research run and reserve learned-seed slots for candidates outside the catalog. Delayed crypto stream observations allow a fresh public quote poll.

- Stream verified Binance spot pairs with public REST fallback. The overview charts stock and crypto price samples by provider time, including gaps.
- Preserve per-family finalists across generations, tune challengers within families and display walk-forward return alongside validation trade count.

- Worker status now uses the supervisor's configured heartbeat timeout.
- A decision-evidence error identifies the affected symbol and allows other instruments in the same paper cycle to record comparisons. Replay reports unavailable storage with HTTP 503.

### Learning from alternative decisions

- Paper checks record each family's signal before future candles arrive. Completed comparisons can influence strategy ranking once enough matching observations accumulate.
- The dashboard shows pending and completed comparisons and provides a read-only replay of each recorded decision.

### Market quotes and algorithm library

- Added independent, bounded Yahoo/Binance quote polling and an automatically refreshing overview with provider timestamps, closed-session, delayed and disconnected states.
- Revalidate candle caches at worker startup, exclude forming bars from new decision history, and explain provider failures without authorizing fills from failed refreshes.
- Added Donchian high/low channel signals, CPU backtesting/CUDA screening integration and readable algorithm rules; retained closed-trade feedback for all six families.
- Fixed neutral RSI for flat prices and zero-RSI handling; removed the hard-coded five-family population assumption.

### Repository privacy and licensing

- Changed `expediential/project-invest` from public to private, verified through GitHub's API on 2026-11-17.
- Adopted an Expediential All Rights Reserved notice for authorized proprietary distributions, retaining earlier MIT rights and third-party license obligations.
- Updated README, contribution requirements and package license metadata; preserved the historical MIT text in `licenses/MIT-legacy.txt`.
- Removed the unused live-engine stub, backend protocol and no-op cache; documented the access audit and remaining limits.

### Automatic worker recovery and trade feedback

- Kept worker heartbeats alive during idle/retry periods and surfaced next attempts, triggers, restart counts and launcher health.
- Added independent child supervision with restart backoff, stale-heartbeat and cycle timeouts, process-tree cleanup and single-owner stack/worker locks.
- Made closed paper positions wake research and new research wake paper checks; launch profiles check every minute.
- Replaced orphan-prone local marker locks, journaled local paper fills, added a PostgreSQL fill transaction and recovered missing trade memory from committed orders.
- Prevented duplicate-candle fills even after interrupted report persistence; retained entry strategy parameters with positions.
- Removed unused supervisor classes, unreachable live-risk code and unused authoritative-state cache writes. Added occupied-port startup diagnostics.

### Crypto automation and optional compute

- Added an isolated USDT crypto paper profile with public completed Binance candles, fractional sizing, recurring research and one-minute paper checks.
- Added documented SMA, RSI, price-channel, Bollinger and MACD seeds; CPU process evaluation and optional CUDA candidate screening preserve independent validation and closed-trade feedback.
- Added saved validation blockers and server compute selection to the overview. Research CPU work no longer blocks the API event loop.
- Added completed-candle stop/take-profit exits and prevented repeated paper fills on the same symbol/candle.
- Protected remote dashboard reads and actions with token login and secure cookies; disabled local auto-login in tunnel mode and corrected the public launcher.
- Added a headless shell launcher, an illustrative Slurm allocation and named-tunnel configuration, plus managed Cosmos setup instructions. No cluster or tunnel is deployed.
- Verified 168 Windows tests, including CUDA on the available RTX 4050; fixed mobile overflow and checked dashboard refresh with saved public-market data. GPU screening excludes every candidate's validation and final holdout rows.

### Reliability audit

- Prevented overlapping paper cycles across API and worker processes, and prevented a second executor from recovering another executor's live jobs. Graceful interruption now records a failed job immediately.
- Persisted portfolio history after HOLD cycles; stale quotes cannot refresh position values or observation timestamps.
- Fixed undersized cache hits and history truncation; rejected malformed, nonfinite, future-dated and wrong-symbol candles, and preserved mock provenance.
- Removed unreachable registry selection and the legacy research-order execution branch. Research cycles are now read-only with respect to paper execution and active-position strategy ownership.
- Added clear worker-state guidance and partial-refresh errors to the overview.
- Removed unused imports and enabled Ruff's undefined-name, unused-import and related checks in CI.
- Removed disabled embedded-worker startup code, ensured failed API startup cleans up resources, and counted healthy idle workers as connected.
- Verified 157 passing tests on Windows, clean Ruff checks and Python compilation; browser refresh displayed saved data and worker guidance without console errors.

### Usability and paper-trading feedback

- Added a simpler dark overview with real portfolio, decision, job and trade-learning data; retained the detailed terminal and research tools.
- Removed confirmation downloads for HOLD decisions, bounded concurrent entry confirmations, and added cycle timing diagnostics and same-process duplicate-cycle rejection.
- Rejected unfinished/stale paper-decision candles and added the configured 30-minute resolution to the shared interval table.
- Added bounded closed-trade feedback, duplicate fill protection for trade memory, and return denominators that include the actual entry quantity and entry fee.
- Fixed negative-score penalties that previously improved a strategy's adjusted ranking.
- Validated 132 tests, Python compilation, and browser loading of the overview and existing evidence ledger. The pre-existing Starlette/httpx deprecation warning remains.

Production latency and trade profitability are not established by these tests. The later reliability audit added shared operation locks; see `docs/RELIABILITY.md` for their scope and remaining limits.

### Security

- Paper-only execution boundary, protected operational API routes, and explicit mock-data controls.

### Research integrity

- Point-in-time local sentiment handling and a final holdout exclusion for walk-forward candidate validation.

### Portfolio monitoring

- Fee-aware paper-accounting reconciliation, duplicate trade-id protection, and append-only portfolio-history snapshots.
- Portfolio summary/history/positions, stored-data quality, and explicit compute-status APIs.
- Portfolio-monitoring data is available through the established dashboard and API; Cosmos is shown as not configured until a verified remote integration exists.
