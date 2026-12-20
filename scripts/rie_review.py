"""Inspect a fixed project module or execute an operator-reviewed script in rootless Podman."""
import argparse
import ast
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def inspect_module(name):
    if name not in ("strategy_signals", "backtesting", "strategy_evolution", "strategy_promotion", "risk"):
        raise ValueError("Module is outside the review list.")
    path = Path(__file__).resolve().parents[1] / "src/project_invest/services" / (name + ".py")
    if path.is_symlink():
        raise ValueError("Refusing linked source file.")
    source = path.read_bytes()
    tree = ast.parse(source)
    return dict(module=name, sha256=sha256(source).hexdigest(),
                definitions=[(n.name, n.lineno) for n in ast.walk(tree)
                             if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))],
                review_lines=sorted({n.lineno for n in ast.walk(tree)
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr in {"shift", "bfill", "backfill", "rolling"}}))


def checked_command(image, code, approval):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Supply a preinstalled, reviewed Podman image ID.")
    if len(code) > 32768 or sha256(code).hexdigest() != approval:
        raise ValueError("Review and explicitly approve this exact script first.")
    return ["podman", "--remote=false", "run", "--pull=never", "--rm", "--network=none",
            "--cap-drop=all", "--security-opt=no-new-privileges", "--read-only", "--read-only-tmpfs=false",
            "--http-proxy=false", "--user=65534:65534", "--pids-limit=16", "--cpus=1",
            "--memory=256m", "--memory-swap=256m", "--timeout=10", "--log-driver=none",
            "--entrypoint=python", "-i", image, "-I", "-B", "-"]


def run_review(image, path, approval):
    if sys.platform != "linux" or os.geteuid() == 0:
        raise ValueError("Requires a non-root Linux compute session with approved rootless Podman.")
    if not path.is_file() or path.is_symlink():
        raise ValueError("Select a regular reviewed Python file.")
    with path.open("rb") as handle:
        code = handle.read(32769)
    command = checked_command(image, code, approval)
    host = subprocess.check_output(["podman", "--remote=false", "info", "--format", "json"], timeout=5)
    config = json.loads(host)["host"]
    if not config["security"]["rootless"] or config["cgroupVersion"] != "v2":
        raise ValueError("Require rootless Podman and cgroup v2.")
    # No mounts, environment forwarding or terminal output from the guest.
    status = subprocess.run(command, input=code, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=20)
    return dict(reviewed_sha256=approval, exit_code=status.returncode)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--inspect")
    group.add_argument("--script", type=Path)
    parser.add_argument("--image", default="")
    parser.add_argument("--approve-sha256", default="")
    args = parser.parse_args()
    result = inspect_module(args.inspect) if args.inspect else run_review(
        args.image, args.script, args.approve_sha256)
    print(json.dumps(result))
