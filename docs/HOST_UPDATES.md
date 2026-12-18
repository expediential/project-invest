# Updating a running paper host

The Windows launchers and `bash scripts/run-crypto.sh` enable automatic updates. A running copy from before this feature needs one manual upgrade. Wait for research and trade checks to finish, stop that terminal with Ctrl+C, then run these commands in a clean main checkout.

```powershell
git pull --ff-only origin main
.\run-crypto.cmd
```

A new host can launch from the updated checkout directly. For a development session that should stay on the local files, use `.\run-crypto.cmd --no-auto-update`. Direct `python -m project_invest launch` requires `--auto-update` to opt in. Standalone API and worker commands stay on their current code.

## What changes during an update

- Every five minutes the parent checks the private project's GitHub main branch. It accepts a descendant of the running commit with a successful push run of `ci.yml` for exactly that commit. This trusts the repository's main branch and its CI workflow. Only use the updater on a checkout you control.
- The host needs noninteractive Git read access to `expediential/project-invest` and GitHub Actions read access. The CI lookup uses the existing Git HTTPS credential helper or the `INVEST_UPDATE_TOKEN` environment variable. If a separate token is needed, use a repository-scoped read-only secret supplied by the host environment. Never put it in a command line, job file, or repository. SSH clones still need the CI lookup credential. The updater does not push to GitHub.
- The updater saves a verified commit reference in local Git metadata and stages the Python package, dashboard and bundled assets in a private temporary directory. It checks imports using the installed Python environment. It leaves your working files, virtual environment, account directory, settings, wallet list and saved forecasts in place.
- A failed download, failed CI, modified checkout, divergent history or failed preflight blocks the switch. Unmanaged environments, including the default Windows setup, require manual core package updates. Those hosts check changed GPU requirements against installed packages when PyTorch is present. A launch from a dirty or non-main checkout runs local code only until restarted.
- A new version waits until research, paper checks and local queued work have released their locks. The supervisor then restarts the API, workers and managed phone viewer with the same options. Expect a short interruption. A failed startup before readiness falls back to the previous code. This cannot reverse database migrations. The outer update manager and shell scripts themselves change on the next manual checkout upgrade.
- The terminal shows the running revision. The dashboard checks `/api/runtime/release` every 30 seconds and refreshes when the revision changes. If you've edited a field, use the offered reload button when ready. A quick Cloudflare tunnel gets a new URL and login on restart. For a stable hostname use an approved named tunnel protected by Cloudflare Access.
- The terminal must remain open. Each installation has its own data and learning history. Updating two machines does not copy account data or join their workers.
- If the terminal closes unexpectedly, check `runtime/last-host-failure.txt` for the most recent supervised failure. It records the UTC time, revision, stage and exit status without saving terminal output or viewer credentials. Check the timestamp because a later successful run leaves this report in place.

## Managed Cosmos job

Confirm the site permits this code, storage locking, network access and any tunnels. Use a private, full Git checkout on persistent storage. Run one paper stack per account. The [Slurm template](../deploy/cosmos.slurm.example) is an example for sites using Slurm. It preserves the GPU and CPU allocation across application restarts and cannot extend a scheduler time limit.

### Connected compute node

Use a clean main checkout with Python 3.11 or newer, venv, pip, approved GitHub access and an approved package index serving the required binary wheels. Run inside an allocation. The Slurm example enables dependency management by default. For a different scheduler use the following command.

```bash
INVEST_MANAGED_DEPS=1 bash scripts/run-crypto.sh --compute cuda
```

Use `--compute full-cpu` on a CPU allocation. Set `INVEST_PYTHON` to the site's Python executable if needed. The first launch installs the checked-out requirements in `runtime/host-environments/`. Later changes to the required packages get a separate environment. The builder uses the configured pip wheel source. For CUDA, that source must supply a compatible PyTorch build and its dependencies. Set site-approved pip constraints before building when a particular CUDA build is required. This does not install drivers, Python, system libraries or Cloudflare.

The updater checks declared versions, runs `pip check`, imports the staged release and tests NumPy and CUDA on GPU jobs before requesting an idle restart. Failed builds keep the active environment and are retried on a later poll. A failed application startup before readiness switches back to the previous interpreter and code. Keep enough persistent disk space for multiple environments. Old environments remain available for rollback. Remove unused copies only when no job or watcher references them. Use `INVEST_MANAGED_DEPS=0` with a manually maintained `.venv` if the site manages packages itself.

### Restricted compute node

When only an approved deployment machine can access GitHub and package indexes, use the same private checkout at the same absolute path with matching OS, architecture and Python module. On that machine start the watcher below. It prepares both the initial environment and CI-approved dependency updates before publishing the shared revision. For CPU jobs use `INVEST_HOST_GPU=0`.

```bash
umask 077
PYTHONPATH="$PWD/src" INVEST_HOST_GPU=1 python3 -P -m project_invest.services.host_environment sync-update --watch
```

After the first verified release, start the allocated compute job from **the same checkout**, including the same Git metadata and runtime directory. The compute host checks the prepared environment offline. It needs no GitHub credentials or package downloads. If the environment is missing, check the watcher's logs and the selected Python and compute mode.

```bash
INVEST_MANAGED_DEPS=1 bash scripts/run-crypto.sh --compute cuda --shared-updates
```

With the example Slurm script set `INVEST_SHARED_UPDATES=1` in the submitted environment. Keep the watcher outside the compute job. Each check runs every five minutes, so a shared deployment can take up to two polling intervals after CI finishes, plus any wait for idle workers. Binance data still requires approved network access. No cluster credentials, submission or site-specific scheduler integration are included.
