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
- A failed download, failed CI, modified checkout, divergent history or incompatible dependency declaration blocks the switch. Changes to core requirements or Python support require a manual environment update. GPU dependency changes are checked against installed packages on hosts with PyTorch. The updater uses the Python `packaging` library for this check and never installs drivers or replaces CUDA wheels. Hosts without PyTorch can continue in CPU mode. A launch from a dirty or non-main checkout runs local code only until restarted.
- A new version waits until research, paper checks and local queued work have released their locks. The supervisor then restarts the API, workers and managed phone viewer with the same options. Expect a short interruption. A failed startup before readiness falls back to the previous code. This cannot reverse database migrations. The outer update manager and shell scripts themselves change on the next manual checkout upgrade.
- The terminal shows the running revision. The dashboard checks `/api/runtime/release` every 30 seconds and refreshes when the revision changes. If you've edited a field, use the offered reload button when ready. A quick Cloudflare tunnel gets a new URL and login on restart. For a stable hostname use an approved named tunnel protected by Cloudflare Access.
- The terminal must remain open. Each installation has its own data and learning history. Updating two machines does not copy account data or join their workers.
- If the terminal closes unexpectedly, check `runtime/last-host-failure.txt` for the most recent supervised failure. It records the UTC time, revision, stage and exit status without saving terminal output or viewer credentials. Check the timestamp because a later successful run leaves this report in place.

## Managed Cosmos job

Confirm the site permits this code, storage locking, network access and any tunnels. Use a private, full Git checkout on persistent storage. Run one paper stack per account. The [Slurm template](../deploy/cosmos.slurm.example) is an example for sites using Slurm. It preserves the GPU and CPU allocation across application restarts and cannot extend a scheduler time limit.

With approved outbound GitHub access and credentials on the compute node, the normal command is sufficient.

```bash
bash scripts/run-crypto.sh --compute cuda
```

If only an approved login or deployment machine can reach GitHub, use a shared checkout. In that checkout on the permitted machine, run the following with site approval. Omit `--watch` for a single verification.

```bash
.venv/bin/python -m project_invest sync-update --watch
```

Start the allocated compute job from **the same checkout**, including the same Git metadata. The compute host reads the local verified reference and requires no GitHub credential in this mode.

```bash
bash scripts/run-crypto.sh --compute cuda --shared-updates
```

With the example Slurm script set `INVEST_SHARED_UPDATES=1` in the submitted environment. Keep the watcher outside the compute job. Each check runs every five minutes, so a shared deployment can take up to two polling intervals after CI finishes, plus any wait for idle workers. Binance data still requires approved network access. No cluster credentials, submission or site-specific scheduler integration are included.
