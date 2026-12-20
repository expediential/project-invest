# Research Intelligence Engine

The private workspace reads historical evidence from Project Invest. The existing strategy gates, risk policy, ledger and worker schedule stay in control of simulated trades. A model can propose hypotheses, review text or explain a report. It has no order, file, shell, network or job-submission tools. The audit and serial baseline are in [RIE audit](RIE_AUDIT.md).

## Start on Windows

From this branch with the normal project virtual environment, finish a crypto research run once. Use a private PowerShell terminal without session recording.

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

The `ollama` adapter uses /api/chat. `openai`, `llama.cpp`, `llama.cpp-rpc` and `vllm` target loopback /v1/chat/completions with streaming usage. The server must support these fields. Model format and quantization are properties of installed weights. Set context, GPU layers, NUMA placement and thread limits on non-Ollama servers before serving. Configure bearer credentials by environment variable name beginning with RIE_BACKEND_. For [llama.cpp RPC](https://github.com/ggml-org/llama.cpp/blob/master/tools/rpc/README.md), a site-managed server must handle private workers. The adapter talks only to its HTTP gateway and requires explicit RPC approval. No RPC worker is created or exposed. See [vLLM serving](https://docs.vllm.ai/en/latest/serving/openai_compatible_server/).

The gateway serializes one inference job and allows two waiting requests per process. Use one gateway process. A request timeout includes queue time. Model requests stream with size limits, redirects disabled and no environment proxy. Counted passes are bounded to one, two, three or four. The task router selects a role and plan, fetches typed snapshot data and optional notes, then generates a draft. Higher budgets add revisions or a separate candidate. A deterministic check scans citations and observed numeric values, signs and units. Unsupported drafts are withheld. A passing scan cannot establish factual accuracy. Review original evidence before acting on a finding.

The primary source S1 is a report UUID. OHLCV features and the chart stop at its catalog timestamp. The chart covers up to 48 recorded closes. D1 fingerprints an optional pasted excerpt. Notes carry their own IDs and provenance. Only the model context is shortened when necessary, with the omitted candidate count displayed. No news scraper, automatic preference import, generated strategy promotion or self-modifying code runs here.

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
- A local Windows hybrid trial on Qwen2.5-Coder 7B with 4096 context and a 20-second keep-alive passed 5/7 probes. Missing-information and tool-format checks failed. The short probes ranged from 0.20 to 4.04 seconds to first text. A separate BTC query confused a loss amount with a percentage. The new guard withheld the invalid draft on retest. These observations do not establish general model accuracy. Only Ollama was exercised with live weights. Other backends were tested with protocol fixtures.

## Troubleshooting

The final Windows suite passed 551 tests, including a Starlette test-client deprecation warning. A second timing comparison of the unchanged simulator produced 0.808 s on main and 0.827 s on the research branch (median of three, same 1200 bars and identical output checksum). Both were slower than the earlier 0.448 s baseline. These short runs on a shared laptop do not establish a speedup or regression. The private API returned all three market reports in 0.24–0.34 s each in a separate local test.

A 401 requires the current research key. A 403 means the host, client or viewer is outside the local boundary. A 503 can mean missing dated evidence, unavailable server, insufficient quota, conservative context bounds, a memory limit, or a credential filter. Check the hardware report, backend inventory and task roles. Keep using evidence-only analysis if inference is unavailable. A missing chart means dated candles for that report were unavailable. No fabricated prices are substituted.
