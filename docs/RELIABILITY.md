# Reliability audit — November 16, 2026

This update targets operational correctness in the existing paper-research application. It does not establish profitability or superiority over competing products.

## Fixed behavior

| Trigger | Previous behavior | Current behavior |
| --- | --- | --- |
| API check overlaps trading worker | Each process held a separate asyncio lock | One shared `paper-trading` operation owner; competing HTTP request returns 409 before ingestion/execution |
| Second job executor starts | Startup could fail another executor's running jobs | Executor ownership is acquired before recovery; competing startup is rejected |
| Executor is stopped while working | Job remained running until recovery at next startup | Job is recorded as failed with manual resubmission guidance |
| Every signal is HOLD | Equity history stopped receiving observations | Completed cycles persist marked portfolio observations without manufacturing trades |
| Market quotes are stale | Marking could imply newly observed prices | Previous position valuation/time is preserved; stale data cannot approve an entry |
| Fresh cache contains fewer bars than requested | Provider fetch was suppressed | Missing history triggers a fetch |
| Small history request refreshes a larger dataset | Stored history could be overwritten with the smaller window | Observations are merged by timestamp and the response is sliced separately |
| Invalid or future candles appear | Invalid OHLC was silently repaired and nonfinite values could pass | Invalid records are excluded; mock provenance cannot be relabelled as real |
| Legacy research execution flag is enabled | Research could submit paper orders outside the dedicated path | Explicit error directs callers to the paper-trading cycle |
| Dashboard worker has stopped | Cadence text did not show whether the worker was connected | Worker state and recovery guidance are visible; partial refresh failures identify potentially stale values |

## Coordination and storage

Local operation ownership uses OS file locks (`msvcrt` on Windows, `flock` on Unix). The file remains in place while ownership is released on context exit or process termination. Deleting lock files is unnecessary and can break coordination.

Postgres uses a dedicated connection with a schema-scoped session advisory lock. PostgreSQL documents that these locks are released when their session ends: [explicit locking](https://www.postgresql.org/docs/18/explicit-locking.html#ADVISORY-LOCKS). This adapter was implemented against the existing connection interface; no live Postgres service was available for integration validation in this audit.

Portfolio, fill history, trade memory and latest-report reads bypass the optional Redis cache. The November 17 runtime update replaces JSON record marker locks with process-owned locks. A local pending-fill journal recovers portfolio and trade history together after process interruption; PostgreSQL uses one transaction for those writes. Events remain separate. Missing trade memory is reconstructed from committed fills with unavailable signal context explicitly labelled. This is not a distributed scheduler, a power-loss guarantee or a multi-host filesystem guarantee. No live PostgreSQL integration environment was available.

Restart all existing application processes after updating. Keep one research worker and one trading worker; the new ownership checks reject accidental overlap rather than increasing concurrency.

The launcher now supervises those roles, restarts exited or unresponsive workers with bounded backoff, and stops the old process tree before replacement. See [automatic runtime behavior and tests](AUTOMATIC_RUNTIME.md). Older binaries must be stopped once before using the new record-lock protocol; deleting lock files is not a recovery procedure.

## Verification

The completed local run passed **157 tests**, Ruff checks and Python compilation. Startup-failure cleanup and authenticated conflict handling are tested through the actual FastAPI lifecycle and routes.

Regression coverage includes two competing processes, forced termination of a test-owned lock holder, competing executor startup, authenticated API conflict/retry, HOLD-cycle history and stale-price preservation, short cache refetch, historical retention, corrupt candles, provenance, and authoritative portfolio reads. All tests use isolated temporary storage. Browser verification checks real saved data, worker guidance and refresh without executing user trades or changing queued jobs.

The repository runs `python -m ruff check src tests`, `python -m compileall -q src`, and pytest in CI. Ruff's `F` rules identify unused imports, undefined names and related defects; this is not proof that every possible dead branch has been found. The pre-existing Starlette/httpx deprecation warning remains tracked separately from passing assertions.
