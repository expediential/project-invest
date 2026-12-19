# Crypto paper trading and managed-cluster setup

## Start locally

Windows and Linux launchers now check for tested releases. See [host updates](HOST_UPDATES.md) for the one-time upgrade, shared Cosmos checkouts, temporary phone link changes and the opt-out flag.

The crypto launcher checks Binance time against Coinbase over HTTPS, using Kraken if Coinbase is unavailable or disagrees, and prints the verified difference from the PC clock. The API, research worker and paper worker share that UTC reference. The launcher refreshes it every five minutes and retries every 30 seconds after a failed verification. This runs with ordinary user permissions. If a worker reports a clock mismatch, candle processing waits for agreement within five seconds. A standalone worker uses system UTC unless it runs under the crypto launcher.

The paper worker checks for entries every minute. When a completed crypto research run finds zero validated strategies across the checked pairs, the research worker tries another catalog rotation after the next confirmation candle closes. With the default profile that is the next hourly close. Once a candidate qualifies, the normal six-hour research interval applies. Closed paper trades can wake research sooner.

From an installed Windows checkout, run `.\run-crypto.cmd`. Keep the terminal open to see paper fills, worker status, the next scheduled check and the local dashboard address. The read-only Cloudflare viewer starts alongside the workers. Open its HTTPS link on your phone or laptop and sign in with the session login shown in the terminal. The host supervises the viewer independently and retries if it exits. Ctrl+C stops the stack. The same host mode is available on Linux with `bash scripts/run-crypto.sh --terminal`.

Automatic compute probes the GPU with a CUDA operation. A working CUDA device screens candidate strategies and CPU workers run independent backtests. On a CPU-only installation, research uses the available CPU allocation. The pool starts at most one worker per candidate, and each worker receives the candle history once per symbol search. Market updates and paper checks follow the configured candle schedule.

The terminal's **Whole PC CPU** percentage measures usage across all programs and cores. A paper check can finish in seconds and then sleep until the next check. For a flat position, the worker checks each validated strategy for an entry, ranks the ones signaling a buy, then applies confirmation and risk checks. A receipt showing **0 approved** gives the top candidate's validation failure.

The phone viewer shows **URL assigned** as soon as Cloudflare returns the temporary address. Wait for **Connected** and the terminal login before opening it. If the connector reports a port 7844 error, the host network needs outbound access to Cloudflare on that port (UDP for QUIC, TCP for HTTP/2). The paper workers continue independently. For a phone on the same private network, keep the host running and launch `.\phone-crypto.cmd` in a second terminal. [Cloudflare Tunnel firewall requirements](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-with-firewall/)

Workers now send heartbeats while idle and the launcher restarts failed/stale workers. Closing a paper position wakes research within the five-second event poll; completed research wakes a fresh trading check. A fill journal and stored candle provenance prevent interrupted cycles from simply replaying a completed candle. Read [automatic operation and its limits](AUTOMATIC_RUNTIME.md).

```powershell
.\run-crypto.cmd
# Local-only terminal. The Cloudflare viewer is disabled.
.\run-crypto.cmd --no-viewer
# Use allocated CPU cores without GPU screening.
.\run-crypto.cmd --compute full-cpu
# Optional: after installing CUDA PyTorch below.
.\run-crypto-gpu.cmd
```

The crypto profile uses public Binance spot candles for BTC/USDT, ETH/USDT and SOL/USDT, a separate simulated 10,000 USDT account in `runtime/crypto_paper`, 15-minute completed candles, hourly entry confirmation, and a paper check every 60 seconds. Research starts immediately and repeats every six hours. Research uses a rolling 365 days (35,040 completed candles per symbol) and evaluates at least 20 candidates over three generations. The one-minute paper check still requests only 480 candles. The parallel profile increases the population on larger allocations so retained winners leave enough fresh trials for each worker. Windows supports up to 61 workers per process pool. No exchange credentials are required. The worker reports provider failures and never substitutes mock prices.

To preload or resume the same download without starting the bot, run `python scripts/backfill_crypto.py` in the installed environment. The first run saves complete ten-day blocks in `runtime/crypto_paper/binance-history`. Each run verifies checksums and timestamps, downloads missing or corrupt blocks again and fetches the latest section directly from Binance. The latest completed candle is checked against three five-minute candles. The script leaves the paper account and research reports untouched.

These launch flags override the corresponding `.env` settings for the child processes only. Other configured validation and risk limits still apply. Do not launch a second profile on the same port. A different account directory keeps stock cash and USDT cash separate.

The overview's **What is blocking a trade?** section reports saved validation evidence. **Latest decisions** reports the actual entry, confirmation, freshness or risk reason. **Next research job uses** defaults to **Use host settings**. Choose a different mode to override that individual job. It does not borrow the phone's GPU or submit a scheduler job. The launcher `--compute` flag controls recurring research workers too.

Run `python scripts/paper_status.py` in a second terminal for a read-only snapshot of the local paper account. On Linux use `python3`. The command uses only the standard library. It flags a heartbeat older than 120 seconds as stale and labels reports from a previous session. Use `--stale-seconds` to match a custom worker timeout. Fills count individual orders. Closed trades count matched entry and exit fills in memory. Scored forecasts include both hits and misses. Trial estimates test a possible calibration, while adjusted forecasts actually used a changed probability. Multiple targets can share one five-minute window.

The crypto profile applies the hourly downtrend check to entries in screening and walk-forward validation. Each candidate sees only completed hours. After rankings are fixed, validation finalists face a separate replay over the last 20% of candles. Missing evidence, no closed trades, a flat or negative after-cost return, or excessive drawdown blocks a new paper entry. The status command shows how many tested finalists broke even or lost money. These are historical simulations. Repeated research cycles can overlap, so they do not provide independent performance estimates.

## What the algorithms and learning do

**From exchange to receipt.** For the default 15-minute paper decision, the worker checks the latest completed Binance candle against three separately requested five-minute candles from the same pair. For hourly confirmation it checks four 15-minute candles. The check covers contiguous time slots, all four prices and base-asset volume. A discrepancy, missing bar or unavailable required refresh stops that decision. A worker can reuse its in-memory verified window until the next bar closes. The trade receipts on the dashboard identify the shorter interval and count. A captured decision stores the actual constituents and replay verifies their digest offline. The cross-check covers the most recent candle in each refreshed series. Other exchanges' display quotes do not supply a missing constituent. [Binance spot candles](https://developers.binance.com/en/docs/catalog/core-trading-spot-trading/api/rest-api/market)

**What uses the GPU.** A GPU miner can give different nonce ranges to different batches and reuse device data between launches. The crypto research worker applies the batching principle to independent candidate strategies. It uploads one price-and-volume matrix, shares rolling indicators across candidates, evaluates families in bounded batches and copies back one score vector. The console reports the measured screen time and training bar count. Selected candidates still undergo CPU walk-forward evaluation before promotion. Utilization falls while the host waits for observations, validates candidates on CPU or has no research queued. Run `python scripts/benchmark_screen.py` inside the CUDA environment for a repeatable synthetic throughput check. [Ethminer's CUDA implementation](https://github.com/ethereum-mining/ethminer/blob/master/libethash-cuda/CUDAMiner.cpp) · [NVIDIA CUDA Best Practices Guide](https://docs.nvidia.com/cuda/cuda-c-best-practices-guide/index.html)

On the RTX 4050 Laptop GPU, an alternating comparison against revision `347805c` measured median screen times of 531 ms before and 125 ms after the change across seven timed runs per version. It used 320 candidates and 4,800 synthetic candles from `scripts/benchmark_screen.py`. The largest absolute difference across corresponding scores was 2.23 × 10⁻¹⁶ or less. This timing covers the screening stage, including transfer of scores back to the host. Download, CPU validation and paper execution have separate costs.

The source-linked catalog is available at `/api/strategies/catalog`. It includes moving-average trend, RSI pullback, closing-price channel breakout, Bollinger band reversion, MACD momentum, Donchian high/low channels, Aroon, Chaikin Money Flow, Rate of Change and the Commodity Channel Index. Evolution varies parameters and compares cost-aware development and walk-forward results. A final holdout is excluded from candidate validation. Known seeds and saved candidates remain available to subsequent searches.

Closed paper outcomes update the existing bounded, sample-shrunk ranking feedback after at least four examples per symbol/family. Open outcomes do not count. Feedback changes selection among eligible candidates; it does not turn failed validation into approval. Inspect the learning panel for sample counts. No trained predictive neural network or profitability guarantee is implied.

Fractional position sizes fix the whole-coin sizing problem for small BTC accounts. Simulated quantity precision is 0.000001; exchange-specific lot sizes and minimum notional rules are not modeled. The application has no live exchange execution adapter. Fees, slippage, completed-candle stop-loss/take-profit exits, stale-data checks and risk limits still apply. Stop checks occur at completed closes, not continuously inside a candle. At most one fill per symbol per completed candle is permitted during normal persisted operation; see [ledger limitations](RELIABILITY.md) for crash consistency.

More frequent polling does not create new 15-minute candles. A working system may hold cash when evidence is insufficient. Removing those gates would conceal weak results, not improve the strategy.

## CUDA and CPU setup

On the tested RTX 4050 Laptop GPU and 12 logical CPUs, a three-generation run on 480 stored Binance BTC/USDT candles screened 318 of 320 exploratory candidates. The two longest-history candidates could not form a validation fold. All ten catalog strategies still received CPU evaluation. In a separate 1,200-candle comparison, the sequential and overlapping implementations produced the same ten catalog scores, trade counts and winning score. These checks used the research engine in isolation from the paper account.

The default installation needs no PyTorch. Install the CUDA build first, then install the project's GPU dependencies from the normal package index in the same environment. This second step supplies NumPy for the PyTorch bridge.

```bash
.venv/bin/python -m pip install torch==2.11.0 --index-url https://download.pytorch.org/whl/cu128
.venv/bin/python -m pip install -e ".[gpu]"
.venv/bin/python -c "from project_invest.services.compute import cuda_info; print(cuda_info())"
```

On Windows, replace `.venv/bin/python` with `.venv\Scripts\python.exe`. This version/index is documented in [PyTorch's official installation archive](https://pytorch.org/get-started/previous-versions/). Use a site-approved NVIDIA driver and CUDA/Python environment; the preflight performs an actual CUDA operation and fails explicitly if the selected wheel/device cannot run it. The local check used PyTorch 2.11.0+cu128 on an RTX 4050. An RTX 5090 or managed-cluster allocation has not been tested here.

If an existing Windows CUDA installation says `Failed to initialize NumPy`, run the following from the checkout. Restart the terminal after the current cycle finishes so previously loaded workers can initialize the bridge again.

```powershell
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: "numpy>=2.3.3,<3"
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -c "from project_invest.services.compute import cuda_info; print(cuda_info())"
```

CUDA screens exploratory candidates in bounded batches while CPU workers start validating catalog and learned candidates with guaranteed places. Each eligible candidate shares a training window ending before the earliest of their validation folds. Candidates without a usable training window are left out of the screen. The terminal reports the number screened, training bars and CPU pool size. The screen holds exposure between entry and exit signals, applies the next bar return and charges turnover including a final liquidation. Only the CPU simulator applies position sizing and protective stops. The 15-minute crypto search mixes filtered and unfiltered rules and samples windows up to 96 bars. Every approved rule remains available for new entries, even when a higher-scoring rule from the same family is waiting. Full CPU evaluation remains the promotion evidence. GPU mode retains catalog and learned seeds and uses all allocated CPU cores for validation. `full-cpu` parallelizes candidate evaluation without CUDA. Linux process affinity and common Slurm/PBS/SGE CPU allocation variables bound the worker count. Execution is single-node; it does not use other cluster nodes or multiple GPUs.

Neither mode promises continuous 100% GPU usage or a speedup for small jobs. Downloads, persistence and sequential orchestration still take time; GPU screening does not accelerate every step. CPU jobs run off the API event loop. Queue cancellation/timeout can discard a result but does not forcibly kill an already-running Python compute thread; use the scheduler's job controls for hard resource limits.

## Managed Cosmos cluster: administrator checklist

The scheduler and site rules are unknown. Ask the administrator for the scheduler name; an interactive GPU allocation command; account/partition and GPU resource syntax; permitted Python/container modules; persistent storage location and file-lock support; outbound market-data access; and whether a Cloudflare tunnel may run inside a compute job. Do not run research on a shared login node. Do not install a system service on a managed node.

Once an allocation is approved, clone the repository onto approved persistent storage. Use the [managed dependency and update instructions](HOST_UPDATES.md#managed-cosmos-job) if package downloads need to run on a different node. Inside a connected GPU allocation with a compatible wheel index, run the following.

```bash
INVEST_MANAGED_DEPS=1 bash scripts/run-crypto.sh --compute cuda --host 127.0.0.1 --port 8000
```

For CPU-only allocations use `--compute full-cpu`. This runs entirely in the terminal. Keep the job alive through the scheduler, not a laptop browser tab. Allocation expiry stops service; stored paper state survives only if the directory is persistent. Run one stack against that directory. NFS/shared filesystem locking must be supported by the site.

If the administrator confirms Slurm, adapt [`deploy/cosmos.slurm.example`](../deploy/cosmos.slurm.example), including partition/account and GPU syntax, then submit from the checkout:

```bash
sbatch deploy/cosmos.slurm.example
squeue -u "$USER"
# Stop the particular allocation when finished:
scancel JOB_ID
```

This template requests one GPU and eight CPU cores for eight hours. It is not evidence that Cosmos uses Slurm. For another scheduler, have the administrator translate those resources and run the same shell launcher inside the allocation. No remote cluster has been configured or deployed by this change.

## Phone/laptop access through Cloudflare

Only continue after the cluster permits outbound tunnels. Follow [Cloudflare's locally managed tunnel guide](https://developers.cloudflare.com/tunnel/features/locally-managed-tunnels/create-local-tunnel/) to install `cloudflared`, authenticate, create a named tunnel and route a hostname on your domain. This launcher uses that CLI workflow. Cloudflare also supports dashboard-managed tunnels; they need a separate site-managed connector process.

On your trusted administration machine, the named-tunnel commands are:

```bash
cloudflared tunnel login
cloudflared tunnel create invest
cloudflared tunnel route dns invest invest.example.com
```

Replace the hostname with yours. Before starting the connector, create a [Cloudflare Access application and allow policy](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/) for that hostname restricted to your identity. Configure Access for every path. On the allocated host, place the tunnel JSON credential and the adapted [`deploy/cloudflared.yml.example`](../deploy/cloudflared.yml.example) in the cloudflared configuration location (`~/.cloudflared/config.yml` for the standard CLI setup). Keep credentials outside the repository with owner-only permissions. The connector needs its tunnel credential; do not copy the account-wide `cert.pem` to a shared compute node.

Set a strong `PROJECT_INVEST_API_AUTH_TOKEN` in the server's private `.env` using an editor. To generate one locally, run `.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(32))"`. Save it in a password manager; never paste it into source control, a URL or shared job logs. Protect `.env` with `chmod 600 .env` on Linux.

Then start within the approved allocation:

```bash
bash scripts/run-crypto.sh --compute cuda --host 127.0.0.1 --port 8000 --tunnel-name invest
```

Open `https://invest.example.com` on your phone/laptop, complete Cloudflare Access, then enter the app token once. The app issues a Secure, HttpOnly, SameSite cookie lasting 12 hours. Remote mode protects dashboard reads and operational APIs and disables localhost auto-login. The origin stays on loopback; do not bind it to an externally reachable interface. Direct API clients must supply the bearer token and satisfy any Access policy.

The app's `--public` quick-tunnel option also requires a configured token and loopback origin, but it is for temporary tests, not a stable deployment. Prefer the named tunnel plus Access for this use. No tunnel/domain has been created yet. If the cluster disallows tunnels, use its approved gateway or VPN instead.

## Verification evidence

A public-data smoke run collected 12,000 completed BTC/USDT candles, evaluated six candidates for one generation, and completed research plus a paper check in 31 seconds on the local machine. Its champion lost money after costs in validation and was not approved; the paper check stayed on HOLD. This is evidence of functioning data/research/execution paths, not a positive trading result or a benchmark for the full three-symbol profile.

Automated coverage includes fractional cash reconciliation, catalog signals/backtests, CPU process evaluation, CPU/CUDA screening agreement, duplicate-candle fill prevention, and authenticated remote reads/login/logout. Existing closed-outcome learning tests cover bounded adjustments and duplicate outcome rejection. No real exchange order, cluster deployment or tunnel connection was made.

Release verification: 168 tests passed on Windows, including actual CUDA screening followed by CPU process validation and a regression excluding validation/holdout bars from screening. Ruff and compilation passed. Browser checks loaded saved real-data results, verified the compute selector and found no console warnings/errors; mobile overflow was corrected and checked at a 390-pixel viewport.
