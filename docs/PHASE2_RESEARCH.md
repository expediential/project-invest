# Phase 2 research delivery — 2026-11-15

## What is executable

The workstation now links to **Alpha Lab · Evidence Ledger** (`/research`). It can queue a 2025 NSE daily snapshot, select immutable datasets, configure a hypothesis and chronological boundaries, run buy-and-hold, trend-following, volatility sizing or a Crypto–NSE opening-gap study, inspect progress/results/rejections, cancel work, reproduce an attempt and compare two attempts. Market Atlas supplies BTC/ETH hourly snapshots. All work runs through the existing single-worker LOCAL-LITE executor; refreshes read stored state. No method submits paper or real orders.

API: authenticated `POST /api/atlas/equity`, `POST /api/experiments`, `POST /api/experiments/{attempt}/reproduce`; existing authenticated job cancellation remains available. Read endpoints: `/api/research/calendar`, `/api/atlas/datasets`, `/api/experiments`, `/api/experiments/{attempt}`, `/api/experiments/compare?left=...&right=...`. Dataset and result responses are the exportable research artifacts. Operational auth and automatic local-launch sign-in are unchanged.

## Market time and source coverage

Version `NSE-CM-2025-v1` implements the 2025 cash-market calendar from official NSE circulars:

- [CMTR65587: annual trading holidays](https://nsearchives.nseindia.com/content/circulars/CMTR65587.pdf).
- [CMTR65729: February 1 Budget session](https://nsearchives.nseindia.com/content/circulars/CMTR65729.pdf).
- [CMTR70319: October 21 Muhurat session](https://nsearchives.nseindia.com/content/circulars/CMTR70319.pdf).

Normal sessions are 09:15–15:30 IST; the February 1 Saturday session uses these hours. The October 21 special session is 13:45–14:45 IST. Holidays and ordinary weekends close the market. This is a versioned historical calendar, not a continuously updated calendar feed. **Only 2025 is covered.** Other years fail before equity ingestion or cross-market alignment; new years and amendments require verified circulars and regression tests. The exclusive end may be 2026-01-01 for a 2025 study.

New Yahoo daily snapshots store provider event time, verified session opening/closing, first observation time, null publication time and an explicit assumed historical availability time (close plus 15 minutes). Incomplete sessions are excluded. Binance records retain completed UTC bars; the cross study additionally assumes a 60-second post-close delay. These buffers do not prove historical publication latency or eliminate provider revision bias. Legacy equity records remain intact and uncertified; the new experiment path requires a fresh versioned snapshot rather than silently relabelling old bars.

The gap study excludes current corporate-action dates reported by Yahoo. Missing adjacent NSE sessions and incomplete overnight crypto intervals are recorded as omissions. It never forward-fills missing market evidence. Prices remain in native currencies; correlations use dimensionless returns. No INR/USDT portfolio aggregation occurs.

## Evidence storage, migration and identity

Atlas keeps immutable canonical JSON snapshots keyed by SHA-256 in its existing SQLite database. Evidence uses `<data_root>/evidence/evidence.sqlite3`. Migration 0 → 1 transactionally creates `experiments`, `attempts` and an experiment lookup index; future schema versions are rejected. No existing Atlas, JSON or Postgres tables are rewritten. The ledger and Atlas are local even if legacy job metadata uses PostgreSQL; multi-host research is not implemented.

Experiment identity hashes the normalized specification, method version and research-source fingerprint. Each explicit execution/reproduction has its own UUID and queue job ID. Equivalent submissions reuse the latest attempt; explicit reproduction creates a new attempt. The ledger counts distinct specifications at submission and records one predeclared candidate per report. Counts are descriptive and cannot reconstruct prior human/external searches.

An attempt is committed before queue dispatch (a durable outbox). If dispatch fails, startup repairs queued dispatch using the same job ID. Interrupted running attempts become failed for manual review, not silently rerun. Result, checksum and terminal status commit atomically. No distributed fencing is claimed. Use one API executor against a data root.

Each attempt captures hypothesis/configuration, dataset references, train/validation/test boundaries, seed, fees/slippage, source fingerprint, Git revision, Python/platform and dependency versions, timestamps, runtime, process CPU time and completion RSS. RSS is whole-process memory at completion, not job peak memory. Exact reproduction checks the stored result checksum and refuses changed research source. The source fingerprint covers the method implementation even when its recorded Git revision predates an uncommitted edit. Restore the recorded source when reproducing across releases.

## Strategy methods and validation

Buy-and-hold holds long exposure. Trend follows the last completed close relative to a trailing mean. Volatility sizing caps long exposure at one and uses the trailing log-return standard deviation to target a configured per-bar volatility (default 1%). Features require availability strictly before the execution bar opens. No scaler or fitted ML model exists; parameters are predeclared, not selected on test data.

Simulation uses fractional units, cash-constrained purchases, bar-open execution with configured adverse slippage and fees, and a predeclared final liquidation. It does not model order-book depth, minimum lot/notional constraints or intrabar limit fills. Equity results are price returns, not dividend-inclusive total returns. This engine is a research simulator separate from the existing paper portfolio.

Reports contain separate chronological training, validation and final holdout performance; two forward validation subwindows; a cost-matched buy-and-hold holdout baseline; doubled fee/slippage sensitivity; actual equity curves; returns, drawdown, costs, exposure and sample counts. Sharpe/annualized volatility are unavailable below 30 samples or with degenerate variance. Annualization uses 252 equity sessions or the declared crypto interval on a 365-day calendar. Fixed rules reject inadequate samples, lack of benchmark outperformance, nonpositive doubled-cost returns or unstable validation folds. Passing only recommends manual review. It never promotes a strategy.

No automatic parameter search is performed. Final holdout labels cannot cross the partition boundary. Repeated manual specifications against the same holdout remain an overfitting risk; this release tracks specifications but does not enforce a global sealed-holdout budget. Purging/embargo is not added because target session windows are disjoint; it will be necessary for overlapping multi-session labels.

## Crypto–NSE method

For each adjacent verified NSE session pair, take full UTC crypto bars after the prior close and with assumed availability strictly before the next opening. Require a contiguous complete BTC and ETH window, with at least three bars each. Record feature availability, decision and target availability separately. Features are per-bar RMS log return (BTC/ETH realized-volatility proxies) and closure-window returns. The target is the absolute next-session opening gap relative to the previous NSE close. Midnight and nonaligned partial hourly intervals are excluded rather than interpolated.

The study reports train/validation/test descriptive statistics, four prespecified closure-to-next-open correlations, validation correlations and holdout intervals. Intervals use 500 seeded moving-block bootstrap draws with five-session blocks and Bonferroni-adjusted per-feature percentile bounds (98.75%, targeting approximate 95% family coverage across four features). This is an approximation under dependence, not a guarantee under regime shifts or nonstationarity. The current study does not search additional lags.

An event is BTC volatility above the training-only quantile (default 80%). Training event/non-event target means generate holdout predictions compared with an unconditional training-mean baseline using MAE. Event-group holdout means are descriptive; no separate event-effect significance claim is made. Fewer than 30 observations in any partition produces **inconclusive**; adequate data with no adjusted interval excluding zero produces **unsupported**. An interval excluding zero would yield exploratory association/manual review, never causation or a profitable trading claim.

## Real study executed

Period: 2025-01-01 through 2026-01-01 exclusive. Data: 8,760 completed hourly BTC/USDT bars and 8,760 ETH/USDT bars from Binance; 249 completed RELIANCE.NS daily sessions from Yahoo, with no missing scheduled sessions. The first session lacks a preceding in-range session and is excluded. The 2025-08-14 corporate-action session is also omitted. Aligned samples: 122 training, 63 validation, 62 final holdout.

Holdout correlations with absolute RELIANCE opening gaps:

| Feature | Correlation | Adjusted moving-block interval |
| --- | ---: | --- |
| BTC volatility | 0.1623 | [-0.1292, 0.4338] |
| ETH volatility | 0.1171 | [-0.1515, 0.3864] |
| BTC closure return | 0.0428 | [-0.3455, 0.4941] |
| ETH closure return | 0.0167 | [-0.4578, 0.4518] |

Conclusion: **unsupported for this instrument, period and method**. This is not evidence that no relationship can ever exist. Only nine holdout sessions met the event threshold, making event estimates especially uncertain. The conditional-mean holdout MAE was about 0.00301 versus 0.00320 for the unconditional baseline; that small difference is not a validated predictive edge.

All three strategy methods and the cross study executed on these real snapshots, and each repeated with identical result checksums. The evidence and data remain in the local ignored runtime directory, not Git. Tests use separate synthetic fixtures and are never included in the real report.

## Measurements, tests and operations

Final verification: **122 tests passed, zero failures**, preserving all 101 baseline tests. One pre-existing Starlette/httpx deprecation warning remains. Python compilation, JavaScript syntax checks for the workstation, Atlas and Alpha Lab, and `git diff --check` passed. The Windows sandbox blocks asyncio socket-pair creation, so pytest ran in the configured virtual environment outside that sandbox. Browser visual QA was not performed.

Final cross-study attempt before the delivery commits: `9a17a2d7a80e49d48bedc4f68e152c8d`; reproduction: `ed0db43898eb40658c064a27a762035b`. Both have result checksum `7e9162c664c924b098141cb1206ce50e4b44469b5e6094c8e7ef464cbf35f079`. Dataset fingerprints: BTC `9984402dc9251920c2d16c0e3099b847930f3dd3f5a2a5255066c5f0c391bad0`, ETH `058075b9b81bd9635746530a50f5b89c308a9e98d4e6ccebf9e39595b131d637`, RELIANCE `dc75e4e3556faed0a65c600027e6983f282292571657eaab1f4fbabe59be52b7`. These local artifacts require the runtime backup; they are not downloaded automatically from Git.

An initial cProfile run of four experiments plus four reproductions on cached data took 13.39 seconds of profiled execution (Windows/Python 3.14). Profiled first-attempt method durations were approximately 0.26s buy-and-hold, 0.21s trend, 0.46s volatility sizing, and 2.74s cross study. These are one-run observations with profiler overhead, not controlled benchmarks or claimed speedups. Profile artifact: `runtime/phase2-research.prof`. No speculative parallelism, GPU acceleration or feature cache was added.

Windows launch: `.\run-project-invest.cmd`. Open the workstation first, then Alpha Lab. Explicit live-data verification: `.venv\Scripts\python scripts/run_phase2_research.py`. Add `--cached` to use the saved full-year snapshots without network calls. This script uses a separate verification job queue to avoid consuming unrelated user work; its results appear in the main evidence ledger. UI-created jobs use the normal queue.

Stop the API/workers before backing up the entire data root, including both SQLite files and legacy queue state. Restore these together. Migration is additive; rolling back code does not require deleting artifacts. No retention deletion occurs automatically.

Remaining work: additional verified calendar years; measured historical publication/adjustment data; enforceable final-holdout search budgets; multi-instrument and multiple-lag validation; event-effect uncertainty; transactionally leased parallel workers; formal cross-platform performance benchmarks and browser visual QA. Cosmos remains explicitly unconfigured, and the existing paper accounting/worker-lease risks remain open.
