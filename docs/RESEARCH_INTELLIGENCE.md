# Research Intelligence Engine

The private workspace reads historical evidence from Project Invest. The existing strategy gates, risk policy, ledger and worker schedule stay in control of simulated trades. A model can propose hypotheses, review text or explain a report. It has no order, file, shell, network or job-submission tools. The audit and serial baseline are in [RIE audit](RIE_AUDIT.md).

## Automatic reviews with the crypto bot

On a configured Windows PC, start the bot once from the project folder. Leave the terminal running. Reviews continue with the browser closed.

```powershell
.\run-crypto.cmd --compute auto --no-viewer
```

**First setup on a new workstation.** Follow [Enable local inference](#enable-local-inference) below. Use an installed local model and an approved workstation profile in `runtime\rie-local.toml`. The bot uses the first eligible general profile for automatic reviews. Keep a minimum of 16 MiB of notebook quota. The file is specific to this workstation and stays out of Git. The launcher starts the review task inside the local API. The inference server, such as Ollama, must already be available on loopback. Missing capacity or an offline server defers inference. The bot keeps checking paper signals.

**Read the results.** Open [Research Intelligence](http://127.0.0.1:8000/intelligence) on the same PC. On first launch the API gets a dedicated key. Copy it privately and paste it in the Research key field. Skip this step for unattended reviews. If you supplied `RIE_TOKEN`, use that secret instead of the file.

```powershell
(Get-Content -Raw .\runtime\rie-key.txt).Trim() | Set-Clipboard
```

Clear the clipboard after signing in. Protect the runtime folder with your user account permissions. **Automatic reviews** shows the latest state, review time and verified close count. **Research history → Show saved** opens the findings and their research IDs. The authenticated `GET /api/rie/reviews` endpoint provides the same status without a hardware scan.

**How learning works**

1. The task rotates through the configured USDT pairs, waiting 30 seconds after each check. It waits for healthy workers, idle research, and a recent paper check linked to the completed Binance research report. A cached candle must retain the matching Binance source and interval.
2. The bot matches each closed paper record to its buy and sell fills, recomputes the net after fees, and rejects duplicate, inconsistent or future outcomes. The model receives aggregate results for that market and the most recent strategy family. Order IDs and broker notes stay out of the prompt.
3. With no verified closes, the first review examines cost sensitivity and reliance on the largest winning exit. On later runs, the engine looks up the three most recent distinct automatic review sources for this pair, excluding the current report. It uses the first valid earlier archive with measured exits, matching the exchange and interval. Python reconstructs the prior results from that archive. The model receives the counts and source reference. Previous model prose and manual notes stay out of this process.
4. A profit that depended on one winner or disappeared after fees and slippage triggers both holdout and stress checks across the finalists. The cost comparison counts only rule exits with a recorded pre-cost result. A strategy that already lost money before costs cannot be counted as losing its profit to costs. The notebook compares survivor counts and flags possible overlap between samples. Prior simulated returns never enter trade memory or strategy breeding. Verified paper losses also trigger stress checks. Qwen selects read-only calculations and Python checks the evidence again before saving.
5. The notebook saves a review when the report or verified outcomes change. It retains up to 12 automatic reviews per market within the configured retention period. Deleting an automatic note leaves its deduplication fingerprint until expiry or replacement so a restart does not recreate it. Manual notes are never evicted to make room for a review.

The crypto entry gate separately requires positive net results after removing the largest winning rule exit in both validation and final holdout. Validation must still meet its minimum exit count after that removal. See the [paired exit experiment](PAIRED_EXIT_REPLAY.md) for results from the shorter target trial.

This is learning through retrieved evidence. Model weights stay unchanged. The separate strategy selector can adjust rankings after at least four eligible outcomes in a group. The model cannot submit orders, override validation or relax risk checks. A historical profit is never counted as a paper fill.

Set `$env:INVEST_RIE_DISABLED='1'` before launching to turn off the integration. Remove the variable to restore it. An explicit `RIE_CONFIG` selects interactive mode. Public and named-tunnel launches omit private research credentials. The separate phone viewer cannot access the workspace. Managed scheduler deployments require their own allocation and setup.

## Standalone workspace on Windows

With the normal project virtual environment, finish a crypto research run once. Use a private PowerShell terminal without session recording.

```powershell
.\.venv\Scripts\python.exe -m project_invest.rie.hardware --storage runtime\crypto_paper
.\scripts\start-rie.ps1
```

Open [Research Intelligence](http://127.0.0.1:8041/intelligence) and paste the temporary key printed by the launcher. Use **Evidence only** to inspect the recorded returns, price series and rule exits without loading a model. Stop the workspace with Ctrl+C. The standalone command leaves the trading service alone. With a separate worktree, run the script from the paper repository and supply the worktree's configuration path using `-Config`. Pass explicit `-Python` and `-Data` paths for other environments.

For the integrated dashboard, configure **only a trusted loopback API process** with `RIE_CONFIG` pointing to a private TOML file and `RIE_TOKEN` from a secret manager (32 or more random ASCII characters). Open the Research Intelligence link on the overview. Use a dedicated secret independent of the operational token. Never forward this API through public proxies or the phone viewer. The optional integration stays disabled in remote-auth mode. Do not put credentials in URL parameters. Gateway logs record route templates and denied access. Standalone Uvicorn request logging is disabled to avoid recording query strings.

## Enable local inference

1. Inspect the hardware JSON. Check the scheduler and actual grant with the administrator. Confirm disk quota for notebook and model storage separately. Hardware detection does not grant permission.
2. Copy [the profile example](../deploy/rie.example.toml) into the ignored runtime directory. Set the scope, CPU and memory ceilings, dedicated notebook quota, timeout and retention. Remove unprovisioned profiles. Enable `approved` only on a machine with permission. Set `-Config runtime\rie.toml` on launch. No models are downloaded by these commands.
3. Configure a trusted, local-only backend. Restrict its own network, logging, context, model directory, CPU threads, RAM and GPU use through the server and operating system. For Ollama, disable cloud features and use an installed model tag. Use the [Ollama local chat API](https://docs.ollama.com/api/chat) and [embedding API](https://docs.ollama.com/api/embed). Set `keep_seconds=0` to unload after each call, or keep a single model warm briefly on dedicated hardware. Profile memory figures must include cache and runtime overhead. Free-memory admission is conservative and can reject an already resident model. It is an estimate, never a hard memory reservation.
4. Select a model, task and pass budget. The API also accepts `profile=auto` and uses the first compatible configured profile in order. Select **Show saved** to inspect private notes. **Retrieve** adds up to three symbol-matched records from the latest 50. Optional vectors use a compatible unload-on-completion Ollama embedding profile. The local example does not provision an embedding model.
5. Never send credentials, private configuration or confidential text. Input and output filters block common credentials and matching environment secrets but cannot identify every sensitive value. Stored text and vectors are unencrypted. Use a private encrypted volume with restricted account permissions. Notebook access is single-operator. Each database access prunes entries older than the configured retention, capped at 500 entries. Export includes text and provenance, excludes vectors. Confirm each deletion. Filesystem snapshots and prior exports have separate lifecycles.

### Interfaces and resource limits

For a controlled strategy comparison, see the [breakout volume replay and its measured losses](BREAKOUT_VOLUME_REPLAY.md).

The `ollama` adapter uses /api/chat. `openai`, `llama.cpp`, `llama.cpp-rpc` and `vllm` target loopback /v1/chat/completions with streaming usage. The server must support these fields. Model format and quantization are properties of installed weights. Set context, GPU layers, NUMA placement and thread limits on non-Ollama servers before serving. Configure bearer credentials by environment variable name beginning with RIE_BACKEND_. For [llama.cpp RPC](https://github.com/ggml-org/llama.cpp/blob/master/tools/rpc/README.md), a site-managed server must handle private workers. The adapter talks only to its HTTP gateway and requires explicit RPC approval. No RPC worker is created or exposed. See [vLLM serving](https://docs.vllm.ai/en/latest/serving/openai_compatible_server/).

The gateway serializes one inference job and allows two waiting requests per process. Use one gateway process. A request timeout includes queue time. Model requests stream with size limits, redirects disabled and no environment proxy. Counted passes are bounded to one, two, three or four. The task router selects a role and plan, fetches typed snapshot data and optional notes, then generates a draft. Higher budgets add revisions or a separate candidate. A deterministic check scans citations and observed numeric values, signs and units. Unsupported drafts are withheld. A passing scan cannot establish factual accuracy. Review original evidence before acting on a finding.

The primary source S1 is a report UUID. OHLCV features and the chart stop at its catalog timestamp. The chart covers up to 48 recorded closes. D1 fingerprints an optional pasted excerpt. Notes carry their own IDs and provenance. Only the model context is shortened when necessary, with the omitted candidate count displayed. No news scraper, automatic preference import, generated strategy promotion or self-modifying code runs here.

## Qwen research workflow

Select the installed Qwen profile, leave **Focus** on **Automatic** and choose a market. The first eligible profile is preselected in the browser. API clients must opt in with a profile name or `auto`. **Evidence only** remains available without a model.

For ordinary market questions the model picks a primary check, scope and optional cross-check from a fixed schema. Python rejects ambiguous or unsupported calls. The model cannot supply quantities, a file path, a ticker override, a price, or an order. The result uses the selected market and typed storage records. Fast selects a plan in one pass. Standard reviews that plan, Deep also proposes an alternative and Research adds an intermediate review. A model can still select an irrelevant check. Inspect the displayed selections and timestamps.

- **Paper fills** distinguishes recorded fills from the most recent check (P1). An absent local ledger does not establish a complete trading history. The Donchian comparison requires a matching report, strategy and contiguous dated candles.
- **Holdout** compares after-cost returns, drawdown and Sharpe using all available finalists. Ranks identify distinct candidates even with matching indicator windows. A retrospective maximum is descriptive only.
- **Cost stress** shows the net result excluding cutoff sales, removes the largest win or subtracts measured costs one additional time. These are separate sensitivity checks. They change no promotion criteria.
- **Indicators** uses the last matching research bar. **Unknown** issues no final check. Verify market freshness in the paper dashboard.
- **Find in excerpt** makes a single isolated extraction request. An accepted value must appear in a verbatim passage in the supplied document (D1). If evidence is missing, the model can abstain. The check establishes text presence only. It cannot establish a quote's relevance. User notes and market results are excluded from this request.

Explicit writing tasks, code, math and attached-document interpretation continue to use the prose workflow. Research memory is opt-in. Neither a stored note nor a generated plan changes model weights or promotes a trading strategy.

### Reproduce the local evaluation

Run these commands using your private profile. Allow the model to unload between suites if required for admission.

```powershell
python scripts/benchmark_rie.py --config runtime/rie.toml --profile local --baseline --show-reply
python scripts/benchmark_rie.py --config runtime/rie.toml --profile local --transfer --show-reply
```

The original seven prompts are unchanged. The baseline uses the original unconstrained system message. The second run adds a short-answer policy and uses [structured output](https://docs.ollama.com/capabilities/structured-outputs) for the tool case. The schema contains allowed operations and argument types. No correct value or argument is sent to the model by the scorer. Duplicate keys, booleans as numbers, fenced text and computed results in place of calls fail. Four additional probes test omitted dates, present amounts, negative arguments and a different tool. Count those separately. An unavailable model is an unscored run.

On 21 December 2026 (workstation clock), a paired run used the same installed Qwen2.5-Coder 7B, Ollama, a 4096-token context, a 64-token output limit, seed 42 and a temporary 20-second keep-alive on the RTX 4050 laptop. The original system instruction scored 5/7. It echoed the missing-data instruction and calculated a sum instead of describing the requested call. The new prompts scored 7/7 on the same inputs and 4/4 on the additional inputs. These are small development checks. They measure short-answer and formatting behavior, not trading accuracy. No weights were trained.

The interactive planner was tested separately against local paper records. Six questions exercised paper activity, combined fee and fill checks, cost stress, holdout returns, technical indicators and an unsupported price prediction. The model sometimes missed the second requested check. The application validates scope and restores explicit comparisons, or declines when it cannot match the question. API responses show both the raw model plans and the effective selection. The page distinguishes a missing or expired research reference, failed strategy validation, a missing entry trigger and the one-hour trend gate.

## Linux and authorized compute jobs

Run discovery inside the allocated compute session. Never start inference on a login node. The [Slurm template](../deploy/rie.slurm.example) is conditional on site confirmation. The template starts the gateway only. It needs an installed project, an approved existing backend in the allocation, job-private loopback, a site-provided key and a shared data directory whose filesystem supports SQLite locking. Use an individual job scope, one task, explicit memory, duration and CPU limits. GPU deployments also require a site-specific GPU allocation and visibility mask. The selector conservatively declines ambiguous GPU mappings. CPU-only jobs should use a CPU backend with GPU access disabled. Configure any container quotas and server reuse in the approved launcher.

For an approved interactive session with the same environment and a scheduler-scoped profile, run the following on the compute node.

```bash
umask 077
python -m project_invest.rie.hardware --storage "$RIE_DATA"
python -m project_invest.rie --data "$RIE_DATA" --config "$RIE_CONFIG"
```

Use a site-approved SSH path from the laptop if forwarding is permitted, for example `ssh -N -L 127.0.0.1:8041:127.0.0.1:8041 user@allocated-node`. Never expose the backend port externally. After a graceful stop, completed saved notes remain accessible. In-flight inference is discarded. Reissue the question after resumption. No interrupted order or model command is replayed.

## Reproduction and tools

- Run `python scripts/rie_replay.py --symbol SOL/USDT --page 0 --start 0 --end 1` for a read-only crypto catalog experiment. It verifies a year of 15-minute bars, reuses walk-forward simulation with hourly confirmation, paper risk limits, fees and slippage, and excludes the final holdout. Each completed strategy emits a JSON line with page, index, report, parameters and data digest. Save stdout privately and resume with the next index against the same report. Verify digest and settings before combining results. The replay does not update the registry.
- Run `python scripts/rie_review.py --inspect strategy_signals` for an allowlisted syntax inventory. Review flagged lines manually. The optional script checker is separate from inference. On approved Linux systems with [rootless Podman](https://docs.podman.io/en/latest/markdown/podman-run.1.html) and cgroup v2, supply a manually reviewed regular file via `--script`, its exact `--approve-sha256` digest and a preinstalled, trusted `--image sha256:…`. It runs assertions without network, host mounts or terminal output and reports the exit code. Limits are one CPU, 256 MiB and ten seconds. Never run untrusted model output automatically.
- Run `python scripts/benchmark_rie.py --config runtime/rie.toml --profile local` for seven fixed short-answer probes. Multiple named profiles can use the same fixtures. Compare identical hardware, server state, context and model revisions. Results include first text latency, end-to-end token rate if supplied, wall time and sampled client RSS. Client memory excludes inference-server peak usage. Use scheduler accounting for backend peak RAM and VRAM. Exact-format failures can include unnecessary explanation.
- An early local trial confused a BTC loss amount with a percentage. The guard withheld the invalid draft on retest. Automatic market checks now render amounts and units from the selected source records. Only Ollama was exercised with live weights. Other backends were tested with protocol fixtures.

## Troubleshooting

The final Windows suite passed 551 tests, including a Starlette test-client deprecation warning. A second timing comparison of the unchanged simulator produced 0.808 s on main and 0.827 s on the research branch (median of three, same 1200 bars and identical output checksum). Both were slower than the earlier 0.448 s baseline. These short runs on a shared laptop do not establish a speedup or regression. The private API returned all three market reports in 0.24–0.34 s each in a separate local test.

A 401 requires the current research key. A 403 means the host, client or viewer is outside the local boundary. A 503 can mean missing dated evidence, unavailable server, insufficient quota, conservative context bounds, a memory limit, or a credential filter. Check the hardware report, backend inventory and task roles. Keep using evidence-only analysis if inference is unavailable. A missing chart means dated candles for that report were unavailable. No fabricated prices are substituted.
