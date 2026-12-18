"""Bootstrap a private, reusable Python environment before importing the application."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import sysconfig
import tomllib

from project_invest.storage.operation_lock import file_operation_lock, OperationBusyError

# The bootstrap interpreter has only the standard library. Only registry packages
# and ordinary version constraints are supported, never pip options or source URLs.
PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9._,-]+\])?(?:(?:>=|<=|==|~=|!=|>|<)[\w.+*-]+,?)*")


class EnvironmentFailure(RuntimeError):
    pass


def requirements(project, gpu):
    minimum = re.fullmatch(r">=(\d+)\.(\d+)(?:\.(\d+))?", project.get("requires-python", ""))
    if not minimum or sys.version_info[:3] < tuple(int(n or 0) for n in minimum.groups()):
        raise EnvironmentFailure("unsupported Python requirement, check the cluster Python module")
    specs = list(project["dependencies"])
    if gpu:
        extra = project.get("optional-dependencies", {}).get("gpu")
        if not extra:
            raise EnvironmentFailure("release has no GPU dependency manifest")
        specs.extend(extra)
    if not specs or not all(isinstance(s, str) and PACKAGE.fullmatch(s) for s in specs):
        raise EnvironmentFailure("unsupported dependency, expected registry package and version constraints")
    return sorted(specs)


def _run(python, args, description, timeout=120):
    # Keep credentials, the local package tree and pip output out of the job log.
    env = {k: v for k, v in os.environ.items() if k not in {
        "INVEST_UPDATE_TOKEN", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV",
        "PIP_TARGET", "PIP_PREFIX", "PIP_USER", "PIP_ROOT", "PIP_REQUIREMENT",
    }}
    if "--dry-run" in args or args == ["pip", "check"]:
        # No configured wheel directory or index may hide a missing package.
        env = {k: v for k, v in env.items() if not k.startswith("PIP_")}
        env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX="1")
    env.update(PIP_NO_INPUT="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    try:
        subprocess.run([str(python), "-I", "-m", *args], env=env, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise EnvironmentFailure(f"{description} failed, check Python, wheel availability and disk quota") from exc


def _validate(python, specs):
    _run(python, ["pip", "check"], "dependency consistency check")
    _run(python, ["pip", "install", "--dry-run", "--no-index", "--only-binary=:all:", *specs],
         "installed version check")


def environment(project, *, gpu, shared, root=Path("runtime/host-environments")):
    """Only the builder installs. A compute-only reader never calls a package index."""
    specs = requirements(project, gpu)
    identity = [sys.implementation.cache_tag, sysconfig.get_platform(), sys.base_prefix, specs]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
    directory = root.resolve() / key
    python = directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    ready = directory / ".ready"
    if ready.is_file():
        _validate(python, specs)
        return python
    if shared:
        raise EnvironmentFailure("shared environment unavailable, run the dependency watcher with matching Python and compute mode")
    try:
        with file_operation_lock(directory.parent / (key + ".lock"), timeout_seconds=900):
            if not ready.is_file():
                print(f"Host dependencies | preparing {key} from binary wheels", flush=True)
                _run(sys.executable, ["venv", str(directory)], "virtual environment creation")
                _run(python, ["pip", "install", "--only-binary=:all:", *specs], "wheel installation", timeout=1200)
                _validate(python, specs)
                ready.touch()
            else:
                _validate(python, specs)
    except (OperationBusyError, OSError) as exc:
        raise EnvironmentFailure("cannot prepare the shared environment, check storage and job locks") from exc
    return python


def selected_python(project):
    return environment(project, gpu=os.getenv("INVEST_HOST_GPU") == "1",
                       shared=os.getenv("INVEST_MANAGED_DEPS") == "shared")


def main(argv):
    if not argv or argv[0] not in {"launch", "sync-update"}:
        raise SystemExit("Expected launch or sync-update")
    mode = "shared" if "--shared-updates" in argv else "build"
    os.environ["INVEST_MANAGED_DEPS"] = mode
    if argv[0] == "launch":
        import argparse
        parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        parser.add_argument("--compute", default="cpu")
        compute = parser.parse_known_args(argv[1:])[0].compute
        os.environ["INVEST_HOST_GPU"] = "1" if compute == "cuda" or (
            compute == "auto" and os.getenv("INVEST_HOST_GPU") == "1") else "0"
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf8"))["project"]
    try:
        python = selected_python(project)
    except EnvironmentFailure as exc:
        raise SystemExit(f"Host dependencies | {exc}") from exc
    os.environ["PYTHONPATH"] = str(Path("src").resolve())
    os.execv(str(python), [str(python), "-P", "-m", "project_invest", *argv])


if __name__ == "__main__":
    main(sys.argv[1:])
