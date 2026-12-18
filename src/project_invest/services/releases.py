"""Read-only GitHub CI verification and isolated source snapshots for managed hosts."""
import io
from importlib.metadata import PackageNotFoundError, version
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import zipfile

import httpx

REPO = "expediential/project-invest"
VERIFIED = "refs/project-invest/verified"
CHANNEL = "INVEST_UPDATE_CHANNEL"
REVISION = "INVEST_HOST_REVISION"
TOKEN = "INVEST_UPDATE_TOKEN"
SHA = re.compile("[0-9a-f]{40}")
RESTART = 75


class UpdateError(RuntimeError):
    pass


def git(*args, stdin=None):
    # Never open credential dialogs inside a managed job. Never print a
    # credential helper's output, command error or configured remote URL.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never",
           "GIT_SSH_COMMAND": "ssh -oBatchMode=yes -oStrictHostKeyChecking=yes"}
    try:
        return subprocess.run(["git", *args], env=env, input=stdin, capture_output=True,
                              check=True, timeout=40).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError(f"Git {args[0]} unavailable or denied") from exc


def _text(*args):
    return git(*args).decode("utf-8").strip()


def checkout():
    remote = _text("remote", "get-url", "origin").lower().removesuffix(".git")
    if remote not in {f"https://github.com/{REPO}", f"git@github.com:{REPO}", f"ssh://git@github.com/{REPO}"}:
        raise UpdateError("unrecognized project remote")
    if _text("branch", "--show-current") != "main" or _text("status", "--porcelain", "--untracked-files=normal"):
        raise UpdateError("updates paused for a non-main or modified checkout")
    return _text("rev-parse", "HEAD")


def _token():
    if token := os.environ.get(TOKEN):
        return token
    query = f"protocol=https\nhost=github.com\npath={REPO}.git\n\n"
    fields = git("credential", "fill", stdin=query.encode()).decode().splitlines()
    for field in fields:
        if field.startswith("password="):
            return field.partition("=")[2]
    raise UpdateError("GitHub Actions read access unavailable")


def ci_passed(sha):
    if not SHA.fullmatch(sha):
        raise UpdateError("invalid commit")
    try:
        response = httpx.get(f"https://api.github.com/repos/{REPO}/actions/workflows/ci.yml/runs",
                             params={"event":"push", "branch":"main", "head_sha":sha, "per_page":1},
                             headers={"Authorization": "Bearer " + _token()}, timeout=12,
                             follow_redirects=False)
        response.raise_for_status()
        runs = response.json()["workflow_runs"]
        if not runs:
            return False
        run = runs[0]
        return (run["head_sha"] == sha and run["head_branch"] == "main" and run["event"] == "push"
                and run["status"] == "completed" and run["conclusion"] == "success"
                and run["head_repository"]["full_name"].lower() == REPO)
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, IndexError, KeyError) as exc:
        raise UpdateError("cannot confirm GitHub CI for main") from exc


def descendant(base, sha):
    if not SHA.fullmatch(sha) or not SHA.fullmatch(base):
        return False
    try:
        git("merge-base", "--is-ancestor", base, sha)
        return True
    except UpdateError:
        return False


def verified(base):
    try:
        sha = _text("rev-parse", "--verify", VERIFIED)
    except UpdateError:
        return base
    return sha if descendant(base, sha) else base


def sync(current, *, confirm_current=False):
    """Publish only a local Git ref. A login node can do this for offline jobs."""
    checkout()
    tip, _, ref = _text("ls-remote", "--exit-code", "origin", "refs/heads/main").partition("\t")
    if ref != "refs/heads/main" or not SHA.fullmatch(tip):
        raise UpdateError("cannot identify the remote main branch")
    if tip == current and not confirm_current:
        return current
    if not ci_passed(tip):
        raise UpdateError("waiting for a successful CI run on main")
    git("fetch", "--no-tags", "--no-write-fetch-head", "origin", "refs/heads/main")
    if _text("rev-parse", "refs/remotes/origin/main") != tip or not descendant(current, tip):
        raise UpdateError("main moved or history diverged")
    # Prepare wheels on the connected host before advertising a revision to
    # compute jobs. Never install into a running worker's environment.
    if confirm_current and os.getenv("INVEST_MANAGED_DEPS") == "build":
        release_python(tip)
    git("update-ref", VERIFIED, tip)
    return tip


def child_env(src, channel, revision):
    env = dict(os.environ)
    env.pop(TOKEN, None)
    if env.get("INVEST_MANAGED_DEPS") in {"build", "shared"}:
        env["PYTHONPATH"] = str(src)
    else:
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(src), env.get("PYTHONPATH"))))
    env[CHANNEL] = str(channel)
    env[REVISION] = revision
    return env


def _check_environment(old, new):
    """A GPU extra can change without invalidating a compatible host environment."""
    for key in ("dependencies", "requires-python"):
        if old.get(key) != new.get(key):
            raise UpdateError("dependency change requires a new environment before activation")
    previous = old.get("optional-dependencies", {})
    required = new.get("optional-dependencies", {})
    if previous.get("gpu") == required.get("gpu"):
        return
    try:
        version("torch")
    except PackageNotFoundError:
        # CPU-only hosts don't need the optional CUDA packages.
        return
    try:
        from packaging.requirements import Requirement
    except ImportError as exc:
        raise UpdateError("install packaging to check GPU dependency changes") from exc
    for spec in required.get("gpu", []):
        requirement = Requirement(spec)
        if requirement.marker and not requirement.marker.evaluate({"extra":"gpu"}):
            continue
        if requirement.url or requirement.extras:
            raise UpdateError("GPU dependency requires manual verification")
        try:
            installed = version(requirement.name)
        except PackageNotFoundError as exc:
            raise UpdateError(f"missing GPU dependency {requirement.name}, see docs/CRYPTO_COMPUTE.md") from exc
        if installed not in requirement.specifier:
            raise UpdateError(f"incompatible GPU dependency {requirement.name}, see docs/CRYPTO_COMPUTE.md")


def release_python(sha):
    from project_invest.services.host_environment import EnvironmentFailure, selected_python

    if not SHA.fullmatch(sha):
        raise UpdateError("invalid revision")
    try:
        project = tomllib.loads(_text("show", sha + ":pyproject.toml"))["project"]
        return selected_python(project)
    except (EnvironmentFailure, ValueError, KeyError, TypeError, OSError) as exc:
        raise UpdateError(str(exc) if isinstance(exc, EnvironmentFailure) else "cannot prepare release dependencies") from exc


def stage(sha, directory, *, python=None):
    """Extract only the Python package and assets, never the checkout or account."""
    if not SHA.fullmatch(sha):
        raise UpdateError("invalid revision")
    if python is None:
        old = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
        new = tomllib.loads(_text("show", sha + ":pyproject.toml"))["project"]
        _check_environment(old, new)
    raw = git("archive", "--format=zip", sha, "src/project_invest")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for entry in archive.infolist():
            if (entry.filename.startswith("/") or "\\" in entry.filename or ":" in entry.filename
                    or ".." in entry.filename.split("/") or entry.external_attr >> 28 == 10):
                raise UpdateError("unsafe release archive")
        archive.extractall(directory)
    src = directory / "src"
    env = child_env(src, directory, sha)
    code = ("import os,pathlib,project_invest,sys;"
            "local=pathlib.Path(os.environ['PYTHONPATH'].split(os.pathsep)[0])/'project_invest';"
            "sys_path=pathlib.Path(project_invest.__file__).resolve().parent;"
            "sys_path==local.resolve() or sys.exit(1);"
            "import project_invest.runtime,project_invest.api.app,project_invest.api.viewer")
    gpu = python is not None and env.get("INVEST_HOST_GPU") == "1"
    if gpu:
        code += ";from project_invest.services.compute import cuda_info;cuda_info()"
    try:
        subprocess.run([str(python or sys.executable), "-P", "-c", code], env=env, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90 if gpu else 45)
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError("release failed import or CUDA preflight" if gpu else "release failed its local import check") from exc
    return src
