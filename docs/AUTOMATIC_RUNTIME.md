# Automatic paper operation and recovery

## Start once

Stop every older Project Invest launcher/API/worker once after updating, then run `run-project-invest.cmd` for the configured stock account or `run-crypto.cmd` for the separate USDT crypto account. Open <http://127.0.0.1:8000>. Do not start both on the same port. Both accept additional launcher arguments, such as `--port 8001`.

The launcher starts the API, research worker and trading worker immediately. Normal launch profiles check paper decisions every 60 seconds, plus a prompt check when a new research report arrives. Local controls authenticate automatically. Research starts immediately and retains its configured periodic schedule. Validation, freshness and risk gates still determine whether a paper order is eligible; an automatic check can correctly result in HOLD.

When a position closes, its committed outcome is recorded in trade memory. The research worker polls for closed outcomes every five seconds and starts a follow-up cycle without needing a button click. Both wins and losses count. Outcomes closed during a running research cycle remain pending for one further cycle. Bursts of completed trades are combined into the next research cycle, rather than creating one duplicate job per notification. The latest research report's start time and covered symbols serve as the durable acknowledgement. Restarting the worker starts research again; it does not lose an unprocessed close.

## Heartbeats and recovery

Workers publish their current state every 15 seconds, including while idle or retrying. Status retains the last successful cycle, its duration, the next scheduled attempt, process ID, restart count and cycle trigger. The launcher also publishes a heartbeat. The dashboard only reports automatic recovery as connected while that launcher heartbeat is fresh.

Ordinary cycle failures retry with increasing delay (5, 10, 20, 40, then at most 60 seconds). A failed child process is restarted independently; it no longer shuts down the entire stack. The launcher detects missing worker heartbeats after 120 seconds by default. It also bounds cycles at 10 minutes for trading and two hours for research. These settings are configurable in `.env`:

```dotenv
PROJECT_INVEST_WORKER_STALE_SECONDS=120
PROJECT_INVEST_TRADING_CYCLE_TIMEOUT_SECONDS=600
PROJECT_INVEST_RESEARCH_CYCLE_TIMEOUT_SECONDS=7200
```

On replacement, the launcher terminates and waits for the old process and its observed compute descendants before starting another. Failed restarts back off from 5 to 60 seconds. It does not start a replacement if the old process cannot be stopped. One launcher/worker role owns a given account, and paper/research cycles also have operation locks. A second launcher on an occupied port fails with an actionable message.

Windows virtual-environment redirectors can run Python in a child process. Supervision accepts a fresh heartbeat from an owned descendant as well as the launcher PID, preventing false restarts of healthy workers.

Automatic recovery requires the launcher and host to remain running. Ctrl+C intentionally stops the stack. Closing the terminal, turning off/suspending the machine, or expiry of a cluster allocation prevents continued trading. For remote operation use an approved persistent allocation or service manager; the launcher cannot revive its own terminated host. API-only mode does not secretly start workers.

## Interrupted paper fills

Local storage writes a pending fill (resulting portfolio plus order) before applying either record. On the next trading cycle, recovery completes that exact fill, deduplicated by order ID. JSON replacement is atomic and file contents are flushed. Local write locks are owned by the process and released on termination; leftover marker files no longer block progress. PostgreSQL performs the portfolio, history and fill writes in one transaction.

Committed fills carry their decision candle and strategy family. Duplicate-candle prevention reads the fill ledger as well as the last cycle report, so a crash before report persistence cannot repeat the same candle's fill. An open position retains its entry strategy parameters. Trade-memory reconciliation recreates missing outcomes from committed fills and labels unavailable signal context rather than inventing it. Recovered cash is not added/subtracted twice.

This covers process interruption, not arbitrary disk corruption or guaranteed durability across power loss on every filesystem. Events are separate records, and recovered memory may lack the original feature/sentiment context. Historical inconsistencies created by old binaries before journaling cannot always be reconstructed. PostgreSQL transaction code has no live-server integration verification in this environment. Back up persistent account storage and restart all old binaries before adopting the new lock protocol.

The manually submitted research queue retains its existing policy: interrupted explicit jobs are marked failed for review rather than blindly resubmitted. Automatic worker cycles continue independently and do not submit real exchange orders.

## Verification

Tests cover idle heartbeats, transient failure retry, a close during active research, close-triggered research without repeated wakeups, research-triggered paper checks, crashed/stale/overlong worker replacement, refusal to replace an unkillable process, release of a killed process's storage lock, interrupted fill recovery and duplicate-candle protection when report persistence fails.

A real subprocess smoke test launched an isolated mock-data stack, waited for research and trading to finish, killed only its trading worker, and observed a new process ID, restart count 1, a completed replacement check, and the original launcher still alive. It did not touch the user's accounts or queued jobs. No profitability claim follows from these operational tests.

Windows verification passed 179 tests in the full regression run, followed by 15 focused lifecycle/startup tests including the additional Windows redirector case. The extended subprocess test kept checking for 70 seconds after replacement and confirmed that healthy workers were not restarted at the 60-second test threshold. Ruff and compilation passed; browser refresh showed a connected launcher, the next check time and restart count without console errors. The existing Starlette/httpx deprecation warning remains.
