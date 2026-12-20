# Research Intelligence Engine audit

Baseline `3d06558` on the Windows paper host, 20 December 2026 (host clock). Inventory covered 201 tracked files including 52 test files. Local pytest passed 527 tests in 461.81 s with a Starlette test client warning while the host was running. CI was green. The synthetic serial benchmark `python scripts/benchmark_research.py --bars 1200 --repeat 3` covered 12 families with a median 0.448 s and result SHA-256 `4950c1e9ebe395ac91db7fcf8415e2e710d1c386d2c90d14a34dcb95d9931bea`. This measures simulator throughput only.

## Boundaries

| Component | Integration decision |
|---|---|
| FastAPI lifespan in api/app.py, private dashboard and separate phone viewer | Attach an opt-in private route. Require authentication independently of local dashboard auto-login. Keep it off the viewer allowlist. |
| container.py, storage/repositories.py | Read selected fields from typed reports and processed candles. Keep credentials, provider responses and raw runtime files out of prompts. |
| Yahoo, Binance, spot history and Market Atlas | Use existing attributed evidence. Do not ingest new data in response to model output. Reject mock inputs for market analysis. |
| research_lab, strategy_evolution, backtesting, strategy_promotion | Keep the training split, costs, holdout, exit and risk gates authoritative. Generated ideas are untrusted text. |
| trading_lab, paper broker, trade and target memory | No model write path or order submission. Keep research notes separate from measured outcomes. |
| LOCAL-LITE queue, ExperimentEngine, supervisor | Reuse evidence identifiers. Keep inference outside the paper loop and the durable trade locks. Never enqueue generated code. |
| services/compute.py and runtime_monitor.py | CPU affinity and NVIDIA telemetry are available. Existing CUDA preflight initializes kernels. Discovery must stay read-only and distinguish cgroup limits from inventory. |
| deploy/cosmos.slurm.example and host updater | Slurm is an example. Scheduler, job permissions, persistent storage and SSH policy remain unknown. No automatic launch on login nodes or unreviewed main updates. |

## Read-only preflight

From a Python environment with this project installed, run `python -m project_invest.rie.hardware --storage .` in an authorized session. Redirect stdout to a private JSON file if needed. No model access, network probe, cluster command, identifier export or elevated permission is required. Python detection covers the active environment and commands on PATH. CPU and memory bounds use affinity, scheduler hints and visible Linux cgroup v2 ancestors. Other limits, shared allocations and cgroup v1 can require manual confirmation. Inventory from nvidia-smi can include unallocated devices. A visibility mask alone does not prove access. Filesystem free space is an upper bound. Ask the site for quota, network and service policy when unknown. Confirm a single task's CPU, RAM, GPU, wall time and scratch budget before configuring inference.

The development machine reported 8 physical cores, 12 logical, one NUMA node, AVX2, 15.64 GiB RAM and an RTX 4050 Laptop GPU with 6141 MiB. No COSMOS resources were measured.

References include [Linux cgroup v2](https://www.kernel.org/doc/html/latest/admin-guide/cgroup-v2.html) and [Slurm resource options](https://slurm.schedmd.com/sbatch.html).
