# Project Invest

[![CI](https://github.com/expediential/project-invest/actions/workflows/ci.yml/badge.svg)](https://github.com/expediential/project-invest/actions/workflows/ci.yml)

**Private, proprietary quantitative research software for Indian equities and cryptocurrency markets.**

On an approved workstation, the crypto launcher can also run [automatic Qwen reviews](docs/RESEARCH_INTELLIGENCE.md#automatic-reviews-with-the-crypto-bot). The private dashboard shows which markets have been reviewed and how many completed paper trades can be verified.

Project Invest is an experimental, paper-only quantitative research workspace. It collects permitted market data, engineers simple features, evaluates bounded strategy candidates, applies independent risk controls, and records simulated portfolio activity. Its purpose is to make research decisions inspectable—not to predict markets or promise returns.

> **Status:** early research software. Paper fills, costs, and performance are simulated. No broker adapter or live trading is supported.

## What works today

### Start automatic crypto paper trading

| On the hosting PC | What happens |
| --- | --- |
| Run `.\run-crypto.cmd` and leave the terminal open | Starts automatic crypto paper trading, research, [tested host updates](docs/HOST_UPDATES.md) and a read-only Cloudflare viewer. The terminal shows worker states, fills, reasons for waiting, and the phone link and login once Cloudflare registers. The full local dashboard is at `http://127.0.0.1:8000`. Ctrl+C stops the stack. |
| Run `phone-crypto.cmd` in a second terminal for same-Wi-Fi access | Open the printed private HTTPS address on your phone. Compare the certificate's SHA-256 fingerprint with the one in the terminal before signing in as `viewer` with the printed password. The PC and phone must be able to reach each other. |
| Run `.\run-crypto.cmd --no-viewer` for local-only use | You can start sharing later with `share-crypto.cmd` and close that separate session independently. |

To check whether the bot is working, open **Paper-trading activity** and compare **Last completed check** with **Next paper check**. Under **Latest decisions**, each instrument has its own outcome.

| What you see | What the worker did |
| --- | --- |
| `DATA UNAVAILABLE` | The worker could not verify an input for that pair. The terminal gives the reason. For a clock error, look for the launcher's verified UTC offset and the next automatic retry. |
| `HOLD / SKIPPED` | The worker checked the pair. The reason distinguishes a failed validation threshold from a validated strategy waiting for an entry. If no checked pair has a validated candidate, the default crypto profile schedules another search after the next hourly close. |
| `PAPER FILL` | The paper account recorded a simulated purchase or sale. The terminal shows the quantity, price and trade ID. A completed round trip wakes research. |

Both viewers accept `--host-port PORT` if you changed the host port. The local viewer generates a self-signed certificate and password for each session, so the browser may show a certificate warning. If your mobile browser cannot show the fingerprint, use the Cloudflare viewer for browser-trusted HTTPS. On an existing private VPN, use `phone-crypto.cmd --address <PC-VPN-IPv4>` and open the printed URL from a device on that VPN.

The Cloudflare viewer requires `cloudflared` on the hosting PC. Install it once with `winget install --id Cloudflare.cloudflared --exact`. The public URL and viewer password change with each sharing session. For a persistent hostname, see the [named-tunnel setup](docs/CRYPTO_COMPUTE.md). [Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/).

Open the HTTPS address beside **Phone viewer** and sign in as `viewer` with the session password. The launcher retries a failed viewer while the PC continues trading. If registration repeatedly times out, check DNS and outbound access on port 7844. [Cloudflare network requirements](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-with-firewall/).

**Private patent document** · [Read the invention disclosure draft](docs/PATENT_DRAFT.md). Repository collaborators can open the draft from the GitHub About link. Filing status is unfiled.

**Check a crypto paper fill.** In the dashboard's trade receipts, “Checked against 3 × 5m” means the worker reconstructed the 15-minute decision candle from that pair's shorter Binance candles. A disagreement blocks the decision. The GPU screens strategy candidates on completed training data, and the terminal reports how long the screen took. [How data, compute and paper execution fit together](docs/CRYPTO_COMPUTE.md)

**Crypto quote coverage.** When a Binance spot poll fails, is delayed, or takes longer than 750 ms, the dashboard requests the exact pair from OKX, Coinbase Exchange and Gate. It displays the first valid recent observation with its venue and trade time. Switching venues starts a new chart segment. If every available observation is old, the dashboard labels the quote delayed. Paper evaluation uses completed Binance candles and can retry a second Binance endpoint on server or connection failures. If the required candles are unavailable, the pair waits.

**Paper trade receipts.** The overview shows fills in the ten most recent ledger entries. For a new automatic fill, compare the reference close to the simulated price after slippage and inspect the fee, source, candle interval and opening time. Older fills can lack source metadata. A skipped or rejected order has a null fill price. **Latest decisions** explains why a paper check bought, sold or held.

**Watch-only wallets.** On the PC overview, select BTC or ETH, enter a public mainnet receiving address and optionally give it a label. The dashboard can track eight addresses. Each Bitcoin row shows confirmed BTC and pending net change. Each Ethereum row shows finalized native ETH. Balance lookups send the address to public services: Blockstream, mempool.space or BlockCypher for BTC, and PublicNode or dRPC for ETH. Signed-in phone viewers can read the watchlist. Only host controls can edit it. If providers stop responding, the last successful balance in this session stays visible with its timestamp and a stale label.

**Portfolio history** shows paper equity or its percentage decline from the highest observed equity in the displayed window. The slider inspects a saved observation. A ring marks the trough of the largest decline, and a break in the line indicates a reporting gap. Stock and crypto price charts also offer one-minute and five-minute views ending at the current server time.

API clients can request `GET /api/portfolio/chart?observations=2000&max_points=120`. The first parameter selects the latest 1–10,000 saved observations and the second limits the response to 8–600 plotted points. Each point carries its snapshot ID and capture time. The API computes risk over the full selected window before reducing the chart, and returns peak and trough IDs for a positive decline. An empty account returns an empty point list and a null drawdown. A private ETag supports conditional GETs. The full history remains available at `/api/portfolio/history`.

Compare `source_digest` across chart requests to check whether they used the same ordered snapshot IDs, capture times and equity values. Changing the display budget preserves this fingerprint. A correction to an unplotted mark changes it. The ETag covers the complete chart response.

The local paper account replays an interrupted portfolio save on the next portfolio read or save. If existing accounting files contain invalid records, the affected API reports an error and the worker preserves those files. Stop the launcher and restore the affected account files from a consistent backup before resuming.

Open **Market prices** on the overview to inspect a stock or crypto pair. The chart keeps the last price in each of the latest 301 active seconds. Select **Last minute** or **Last 5 minutes** to see observations within that window of server time, including gaps. **All samples** includes retained observations from earlier sessions. The browser checks for updates every five seconds. Stocks use Yahoo regular-session quotes. The crypto launcher streams Binance public spot aggregate trades and polls during interruptions. [Binance public market data endpoints](https://developers.binance.com/docs/binance-spot-api-docs/faqs/market_data_only).

Multi-generation research now reserves some trials for tuning parameters within individual algorithm families. It retains each family's best evaluated trial across generations for the strategy registry and forward comparisons. Expand **Algorithm comparison** under **What is blocking a trade?** to compare walk-forward returns and trade counts after the next research cycle. Those results participate in candidate selection and therefore still require prospective evaluation.

During paper checks the system records what each of ten strategy families would do using the same completed candles. Open **Learning from alternatives** on the dashboard to see how those choices compared after fees and slippage, and replay a decision with its original inputs. [How the system learns from these comparisons](docs/DECISION_EVIDENCE.md).

**Why a paper entry can qualify below 50% wins.** The usual win-rate target is configurable. With payoff validation enabled, a lower-win-rate candidate can qualify with at least 20 closed validation trades, positive net return and positive Sharpe, and enough net profit to absorb removal of its largest winning trade. The configured minimum trade count, profit factor, drawdown, coverage and consistency checks still apply. Older reports without the largest win need fresh research to use this route. Set `PROJECT_INVEST_ALLOW_PAYOFF_VALIDATION=false` to require the configured win rate for every entry.

**Strategy library.** The catalog includes 360 named, executable variants across twelve families, five lookback profiles and six entry conditions. Open **Strategy library & research results**, choose a method, variant and instrument, and filter variants by the outcome of their last paper validation. Each checked variant shows its data source and walk-forward result. Older checks can have an unrecorded verdict. Each completed research cycle evaluates one catalog variant per family for each instrument it checks, alongside learned and exploratory candidates. Thirty such cycles cover the library for that instrument. Progress resumes after restarting the host. Paper checks run on their own schedule.

A strategy with four qualifying closed paper positions on that instrument can use its own after-cost outcomes in ranking. Earlier in its history it uses family evidence. Paper entries still require validation and risk approval. Catalog checks, completed paper positions and hypothetical forward comparisons are counted separately.

- **Updating market prices:** the overview polls a shared Yahoo/Binance quote feed with provider timestamps and explicit closed/delayed/disconnected status. A readable eight-family algorithm library includes Aroon trend strength and Chaikin Money Flow. See [feed behavior, candle refresh and learning](docs/MARKET_FEED.md).

- **Crypto automation and compute:** `run-crypto.cmd` starts public Binance data, a separate fractional USDT paper account, recurring research and one-minute paper checks. Eight documented algorithm families, allocated-CPU evaluation and optional CUDA candidate screening are implemented. The overview explains validation blockers and offers a compute selector. See [GPU installation, headless Cosmos setup and authenticated Cloudflare access](docs/CRYPTO_COMPUTE.md). Cluster deployment is not configured.

- **Simple overview:** portfolio value, saved equity history, decision reasons, completed-trade learning, research queue and open positions. The existing detailed workstation is at `/terminal`; Market Atlas and Alpha Lab remain connected from the top navigation.
- **Run reliability:** paper cycles reject overlapping API/worker runs; executor ownership prevents a second executor from failing another process's active job. Completed HOLD cycles save portfolio history, and the overview reports worker health with recovery guidance. See [audit evidence and remaining limits](docs/RELIABILITY.md).
- **Closed-trade feedback:** after at least four completed outcomes for a symbol/strategy family, a bounded, sample-shrunk after-cost adjustment influences eligible strategy rankings. Open/future outcomes are excluded and replayed fills do not create extra examples. This is a rule-based feedback mechanism, not a trained predictive model.
- **Faster paper checks:** HOLD decisions skip unnecessary confirmation downloads. Potential entries fetch distinct confirmation intervals concurrently (maximum three), with a 20-second timeout per request. Missing, stale or unfinished confirmation data cannot approve an entry. Validation and risk gates still apply.

- **Alpha Lab / Evidence Ledger:** authenticated, queued buy-and-hold, trend, volatility-sizing and Crypto–NSE opening-gap experiments; chronological partitions, cost sensitivity, immutable input references, result checksums, reproduction and comparison. The verified NSE research calendar currently covers **2025 only**. See [methods, actual findings and limitations](docs/PHASE2_RESEARCH.md).

- **Market Atlas:** queued public Binance spot-history ingestion, indexed local cache, completed UTC candles, dataset fingerprints, and equity/crypto history views. Open **Market Atlas · equity / crypto** from the workstation. BTC/USDT, ETH/USDT, SOL/USDT and other supported spot pairs can be requested. See [scope, usage and limitations](docs/ALPHA_GRID.md).

- FastAPI workstation dashboard and read-only health/runtime, market, portfolio, trade, event, analytics, portfolio-summary/history, data-quality, and compute-status endpoints.
- Read-only portfolio-summary/history/position APIs with fee-aware accounting, stored-snapshot performance history, data-quality status, and an honest local/Cosmos compute-status view.
- Explicit research-only and paper-trading worker modes, local JSON storage, optional Postgres/Redis storage paths, and Yahoo or explicitly opted-in mock data.
- Basic technical features, twelve rule-based strategy families, cost-aware backtests, promotion gates, risk limits, and paper portfolio accounting.
- Point-in-time local sentiment observations and a walk-forward candidate validation path that excludes a final holdout.
- A bounded `LOCAL-LITE` research queue: one durable, research-only job at a time, with heartbeats, timeout, explicit cancellation requests, and safe interrupted-job recovery.
- Cached local runtime telemetry for CPU/RAM/disk/network/API-process use, with optional NVIDIA telemetry when `nvidia-smi` is genuinely available.

Model training, rigorous portfolio optimization, external event ingestion and Cosmos/HPC access remain planned. The local experiment ledger is implemented; it does not provide distributed execution or production guarantees.

## Architecture

```mermaid
flowchart LR
  P[Yahoo, Binance or explicit test mock provider] --> I[Ingestion and provenance]
  I --> S[Local JSON or Postgres storage]
  S --> F[Feature engineering]
  F --> R[Strategy evaluation and validation]
  R --> G[Promotion and risk gates]
  G -->|research worker| E[Research-only report]
  G -->|paper worker only| B[Paper broker]
  B --> S
  A[FastAPI dashboard/API] --> S
```

## Quick start

Windows PowerShell:

For an already installed checkout, start everything with `.\run-project-invest.cmd` (or double-click that file). It launches the local API and workers and connects local controls automatically. Restart the launcher after updating the code. First-time installation follows below.

The launcher now supervises its children: heartbeats continue while workers wait, failed checks retry, and exited/stale/overlong workers are replaced with backoff. Paper checks run at startup and every minute. Every completed paper position (win or loss) wakes research; new research wakes another paper check. Keep the CMD window and computer running. See [automatic operation and recovery](docs/AUTOMATIC_RUNTIME.md).

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
Copy-Item .env.example .env
# Set PROJECT_INVEST_API_AUTH_TOKEN in .env before using operational routes.
.venv\Scripts\python -m project_invest api --host 127.0.0.1 --port 8000
```

Linux/macOS:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
cp .env.example .env
.venv/bin/python -m project_invest api --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. Read-only routes are available without a token. The normal local `launch` command creates a temporary token and signs the localhost dashboard in automatically for that run. Direct API calls require `Authorization: Bearer <PROJECT_INVEST_API_AUTH_TOKEN>`; API-only and non-local runs without a token return a safe `503` response.

The workstation is read-only on refresh: chart and feature panels use already stored data and never trigger a provider request. Its runtime strip distinguishes API, storage, stored-market-data freshness, research-worker heartbeat, trading-worker heartbeat, and unavailable remote compute. Research requests are queued to LOCAL-LITE; the authenticated paper-trading control remains explicit.

The Runtime / Compute view samples on a bounded background interval (five seconds by default) and serves the latest cached sample. It never gathers telemetry in a dashboard request. If `psutil` or NVIDIA tooling is absent, the relevant metric is shown as unavailable rather than zero. The **Queue Research Cycle** control is authenticated and creates a local research-only job; it does not trade, submit orders, or auto-restart interrupted work.

## Running the system

```powershell
# Research only; cannot submit paper orders.
.venv\Scripts\python -m project_invest worker --mode research

# Paper-trading worker. It still rejects live execution and mock/unknown data.
.venv\Scripts\python -m project_invest worker --mode trading

# Convenience launcher: API plus the two separate workers.
.venv\Scripts\python -m project_invest launch --host 127.0.0.1 --port 8000
```

Use one launcher and one worker of each role against shared storage. Ownership checks prevent duplicate stacks, worker roles, paper cycles and research cycles. Local fills use a recoverable journal; PostgreSQL fills use a transaction. Events and learning records are separate, with missing trade memory reconciled from committed fills. Restart all existing processes after this update so they use the same locking protocol.

### LOCAL-LITE monitoring and jobs

`LOCAL-LITE` deliberately allows one research job at a time. Its CPU and memory configuration values are monitoring thresholds, not operating-system process-kill limits. Inspect cached status at `GET /api/runtime/monitor`, durable jobs at `GET /api/jobs`, and the combined component view at `GET /api/runtime/status`.

On Windows, update dependencies after pulling this change and start as usual:

```powershell
.venv\Scripts\python -m pip install -e .[dev]
.\run-project-invest.cmd
```

Jobs left `running` by a stopped executor are marked `failed` at next startup with a manual-resubmission message. A Cosmos backend interface exists only as an explicit `not_configured` placeholder. Before implementing it, confirm cluster authentication, scheduler, allocation, container/runtime, storage, network, logging, data-governance, cancellation, and quota requirements with the administrator.

## Configuration and data safety

| Variable | Safe default | Meaning |
| --- | --- | --- |
| `PROJECT_INVEST_EXECUTION_MODE` | `paper` | The only supported execution mode; `live` fails startup. |
| `PROJECT_INVEST_BASE_CURRENCY` | `INR` | Three-letter display currency for paper-portfolio reporting. It does not convert market values. |
| `PROJECT_INVEST_MARKET_DATA_PROVIDER` | `yahoo` | Market provider. |
| `PROJECT_INVEST_ALLOW_MOCK_DATA` | `false` | Mock data requires this plus `development` or `test` environment. |
| `PROJECT_INVEST_API_AUTH_TOKEN` | unset | Required for cycle-triggering API routes. Never commit it. |
| `PROJECT_INVEST_STORAGE_BACKEND` | `local` | `local` or configured `postgres`. |
| `PROJECT_INVEST_RESEARCH_LOOP_ENABLED` | `false` | Embedded API loops are unsupported and fail startup. |
| `PROJECT_INVEST_RUNTIME_MONITOR_INTERVAL_SECONDS` | `5` | Background telemetry sampling interval; dashboard requests read the cached sample. |
| `PROJECT_INVEST_LOCAL_LITE_CONCURRENCY` | `1` | Fixed single-concurrency research queue profile. |

Yahoo availability, timestamps, corporate actions, exchange calendars, and intraday coverage are limitations. Provider failures do not silently turn into synthetic data. Mock candles are clearly marked and are rejected at the paper-trading boundary unless deliberately enabled for tests/development.

## Research and paper-trading limitations

Backtests include configured fees and slippage but remain simplified simulations. A strategy is selected from development data; walk-forward validation reserves a final holdout from candidate validation. Local historical sentiment requires both publication and observation timestamps—legacy static sentiment is not used to reconstruct historical features. Results remain vulnerable to data quality, survivorship bias, market-regime changes, execution assumptions, and multiple-testing bias.

Paper orders model fills, fees, cash, positions, realized P&L, and marked-to-market equity. They are not real orders or realized financial returns. Risk controls are independent of strategy scores, but this prototype is not production-ready.

## Tests and CI

```powershell
.venv\Scripts\python -m compileall -q src
.venv\Scripts\python -m pytest -q --basetemp .tmp_pytest -p no:cacheprovider
```

CI runs these checks on pushes to `main` and external pull requests. Tests use deterministic fixtures and do not require market-provider access, broker credentials, or private data.

## Docker and deployment

Docker Compose files exist for local experimentation and a VM topology, but they require a deliberately configured `.env`. Before any accessible deployment, use HTTPS, restrict network access, configure an operational token, keep paper mode, and set mock fallback/data to false. The current deployment guides require revision before public deployment; do not treat them as a production hardening guide.

## Documentation

- [Architecture](ARCHITECTURE.md)
- [Implementation audit](docs/IMPLEMENTATION_AUDIT.md)
- [Research risk register](docs/RESEARCH_RISK_REGISTER.md)
- [Roadmap](docs/ROADMAP.md)
- [UI and reliability audit](docs/UI_AND_RELIABILITY_AUDIT.md)
- [Contributing](CONTRIBUTING.md)
- [Security policy](SECURITY.md)
- [Changelog](CHANGELOG.md)
- [Proprietary license notice](LICENSE)
- [Third-party and historical license notices](THIRD_PARTY_NOTICES.md)
- [Repository access and licensing audit](docs/REPOSITORY_ACCESS_AUDIT.md)

Cosmos/HPC is a future optional research accelerator. It must remain separate from order execution and is not integrated or assumed available.

## Contributing and license

Copyright (c) 2026 Expediential. All Rights Reserved. Newly proprietary-licensed code requires prior written authorization from the appropriate copyright holder to use, copy, modify, redistribute, sublicense, or commercialize, except where applicable law permits otherwise. Repository access alone grants no reuse rights. See [LICENSE](LICENSE).

Earlier MIT-distributed versions retain their existing permissions; third-party components retain their own licenses. Making the repository private restricts future access but does not erase public forks or previously obtained copies. Outside contributions require prior authorization and an agreed contribution and intellectual-property arrangement; read [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
