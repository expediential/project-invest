# ALPHA GRID: Market Atlas delivery — 2026-11-15

**Phase 2 update:** the subsequent [research delivery](PHASE2_RESEARCH.md) adds a sourced 2025 NSE calendar, daily equity snapshots, reproducible queued experiments and an executed Crypto–NSE opening-gap study. The remaining sections below describe the original Market Atlas delivery; their statements that experiment runners and all holiday datasets are absent are superseded by that update. Calendar years beyond 2025 remain unconfigured.

## Verified scope

This increment delivers the crypto historical-data vertical slice of Milestone A. It preserves the NSE research, portfolio, authentication, launcher and LOCAL-LITE queue. Milestone A is not fully complete: an exchange-verified NSE holiday/special-session dataset and migration of legacy equity bars to certified availability timestamps remain necessary. Milestones B–F are not claimed complete.

Open the workstation, then **Market Atlas · equity / crypto**. Select an asset class and instrument to read cached history. Use **Queue history** to explicitly request spot data over a UTC date range. Refresh job status and then stored history after completion. The date-range end is exclusive. Job errors remain visible. The local launcher supplies authentication through the existing cookie; API-only users can provide their operational token in memory on the page. Refresh does not start ingestion, training or trading.

## Data architecture and provider decision

Identities are namespaced, e.g. `BINANCE:SPOT:BTC/USDT` and `NSE:EQUITY:TCS.NS`. Quote currencies remain separate: USDT is not USD or INR and no portfolio conversion is implied. Exchange metadata supplies tick size, quantity step, minimum quantity and notional constraints. Default crypto entries remain unverified until metadata is retrieved. Any supported public spot pair can be entered, not just BTC/ETH/SOL.

The adapter uses Binance's public **market-data-only** host, `https://data-api.binance.vision`, with `/api/v3/exchangeInfo` and `/api/v3/klines`. No keys or private/order endpoints are used. Direct HTTP was chosen over CCXT for this first single-venue implementation: existing httpx covers the two needed endpoints without an additional exchange abstraction dependency. CCXT remains a future choice if more venues justify it.

References: [official market-data-only API](https://github.com/binance/binance-spot-api-docs/blob/master/faqs/market_data_only.md), [official REST specification](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md).

Supported intervals: 1m, 5m, 15m, 1h, 4h, 1d. Requests are capped at 10,000 intervals and 100 disjoint cache gaps. Pages request at most 1,000 bars. Timeout is 15 seconds per HTTP request, with three attempts for network failures, 429, and selected 5xx responses. Exponential delays respect numeric Retry-After up to 30 seconds; larger waits fail for later manual retry. Permanent errors including regional restrictions are surfaced without changing hosts. No synthetic fallback exists. Historical delistings, outages and exchange coverage can yield gaps; missing observations are never forward-filled.

Historical cache and immutable dataset snapshots use SQLite under `<data_root>/atlas/atlas.sqlite3`, schema version 1, parameterized queries, composite candle identity and transactional batches. The standard library avoids a new dependency/service. Existing local JSON/Postgres repositories remain untouched for equities and job metadata. Atlas is local even when the existing metadata backend uses Postgres; it is not a shared-cluster data lake. SQLite was selected for indexed incremental reads, not a claimed performance improvement. Parquet/DuckDB remain deferred until workload measurements justify them.

Only missing intervals are downloaded. Each ingestion records the exact bars, instrument metadata, requested range, completed cutoff and missing opening timestamps in a canonical JSON snapshot keyed by SHA-256. This is dataset provenance, **not** a complete experiment ledger: strategy/configuration versions, validation splits, model artifacts and reproduction runners still belong to Milestone B. Snapshots are retrievable at `/api/atlas/datasets/{fingerprint}`. Repeating a complete fixed historical range returns the same fingerprint without another network call.

## Calendar and availability semantics

Crypto intervals are aligned to UTC and run through weekends. Candle open time and completed-bar availability are separate; provider close time must match the declared interval and unclosed candles are excluded. OHLC must be finite, positive and internally consistent; volume must be nonnegative. Duplicate timestamps collapse only when values agree; conflicting duplicate responses fail.

`NSECalendar` supports explicit annual holiday coverage and special-session/closure overrides, regular weekday 09:15–15:30 IST sessions, and conversion to UTC. Unknown years fail closed. No holiday dataset is bundled or claimed authoritative. Legacy equity history remains readable but is labelled with unverified completion and holiday coverage. It must not enter a certified crypto-to-NSE study until this gap is resolved. Test holiday dates are synthetic fixtures, not an exchange calendar.

## Execution, validation and compute boundaries

The existing durable queue accepts `crypto_ingestion` jobs alongside research cycles. HTTP submission only writes a job; the single local executor dispatches ingestion and stores the dataset reference. Existing cancellation requests, timeout and interrupted-job recovery behavior are preserved. Cancellation during execution is cooperative and may leave useful cached bars. Cross-process leases/fencing and shared storage are still required before enabling multiple API executors. REMOTE/Cosmos remains unconfigured.

The legacy simulator and risk service are unchanged. Crypto cache data is not fed to their equity-sized orders or INR portfolio. Existing same-bar simulation assumptions, annualization limitations and nontransactional portfolio transitions remain documented risks. No new investment or cross-market predictive validation has been implemented. Do not interpret dataset checksums, gap checks or passing software tests as proof of alpha.

## Verification and operations

Offline tests cover all three requested pairs plus ADA, pagination, duplicate/conflicting bars, incomplete bars, missing intervals, bounded errors/recovery, cache reuse, stable fingerprints, timestamp/range validation, calendar boundaries, authentication and queued ingestion through HTTP to durable results. The pre-existing suite is retained. The real public smoke run retrieved 24 completed hourly bars with zero gaps for each of BTC/USDT, ETH/USDT and SOL/USDT. No runtime speedup or performance benchmark is claimed.

Final verification: **101 tests passed**, zero failures, one existing Starlette/httpx deprecation warning. Compilation, Market Atlas JavaScript syntax and whitespace checks passed. A browser visual check was not performed.

Windows launch: `.\run-project-invest.cmd` from the repository directory. Open the home dashboard first for automatic local authentication and follow the Atlas link.

Explicit live-provider smoke check: `.venv\Scripts\python scripts/smoke_crypto.py`. This contacts the public provider and persists one day of hourly history; it is separate from offline CI.

For backup, stop the launcher/API and workers before copying the entire configured data root, including `atlas/atlas.sqlite3` and existing job metadata. Restore the complete stopped-state backup before restarting. Do not delete the cache while jobs are active. No retention deletion is automatic; versioned snapshots will grow with distinct requests.

Next milestone: verified NSE schedule and equity completed-bar migration, then deterministic experiment specifications/runners and chronological benchmark validation. Only after those contracts pass should the first crypto-to-NSE event study be exposed.
