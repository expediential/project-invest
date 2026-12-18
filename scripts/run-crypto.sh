#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ ${INVEST_MANAGED_DEPS:-0} == 1 ]]; then
    export PYTHONPATH="$PWD/src"
    exec "${INVEST_PYTHON:-python3}" -P -m project_invest.services.host_environment launch --profile crypto --auto-update "$@"
fi
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
exec .venv/bin/python -m project_invest launch --profile crypto --auto-update "$@"
