# Changelog

All notable changes are documented here. This project follows a Keep a Changelog-style format and has not published a release yet.

## [Unreleased]

### Usability and paper-trading feedback

- Added a simpler dark overview with real portfolio, decision, job and trade-learning data; retained the detailed terminal and research tools.
- Removed confirmation downloads for HOLD decisions, bounded concurrent entry confirmations, and added cycle timing diagnostics and same-process duplicate-cycle rejection.
- Rejected unfinished/stale paper-decision candles and added the configured 30-minute resolution to the shared interval table.
- Added bounded closed-trade feedback, duplicate fill protection for trade memory, and return denominators that include the actual entry quantity and entry fee.
- Fixed negative-score penalties that previously improved a strategy's adjusted ranking.
- Validated 132 tests, Python compilation, and browser loading of the overview and existing evidence ledger. The pre-existing Starlette/httpx deprecation warning remains.

The cycle lock is process-local; it is not a distributed execution lease. Production latency and trade profitability are not established by these tests. Run only one worker of each role against shared storage.

### Security

- Paper-only execution boundary, protected operational API routes, and explicit mock-data controls.

### Research integrity

- Point-in-time local sentiment handling and a final holdout exclusion for walk-forward candidate validation.

### Portfolio monitoring

- Fee-aware paper-accounting reconciliation, duplicate trade-id protection, and append-only portfolio-history snapshots.
- Portfolio summary/history/positions, stored-data quality, and explicit compute-status APIs.
- Portfolio-monitoring data is available through the established dashboard and API; Cosmos is shown as not configured until a verified remote integration exists.
