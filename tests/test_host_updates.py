from contextlib import ExitStack
import io
from pathlib import Path
from types import SimpleNamespace
import zipfile

import httpx
import pytest

from project_invest.api.release_ui import release_page
from project_invest.services import host_updates as host, releases
from project_invest.storage.data_lake import LocalDataLake
from project_invest.storage.operation_lock import OperationBusyError

BASE = "a"*40
NEXT = "b"*40


def test_ci_requires_exact_repo_branch_event_and_success(monkeypatch):
    monkeypatch.setenv(releases.TOKEN, "test-only")
    run = {"head_sha":NEXT, "head_branch":"main", "event":"push", "status":"completed",
           "conclusion":"success", "head_repository":{"full_name":releases.REPO}}
    changes = {}

    def get(url, **kwargs):
        assert url == f"https://api.github.com/repos/{releases.REPO}/actions/workflows/ci.yml/runs"
        assert kwargs["params"]["head_sha"] == NEXT
        assert not kwargs["follow_redirects"]
        return httpx.Response(200, request=httpx.Request("GET", url), json={"workflow_runs":[run | changes]})

    monkeypatch.setattr(releases.httpx, "get", get)
    assert releases.ci_passed(NEXT)
    for changes in ({"head_sha":BASE}, {"head_branch":"other"}, {"event":"pull_request"},
                    {"status":"queued"}, {"conclusion":"failure"}, {"head_repository":{"full_name":"other"}}):
        assert not releases.ci_passed(NEXT)


def test_sync_never_fetches_failed_ci_or_advances_to_divergent_history(monkeypatch):
    commands = []
    def git(*args):
        commands.append(args)
        if args[0] == "ls-remote":
            return (NEXT + "\trefs/heads/main").encode()
        return NEXT.encode()
    monkeypatch.setattr(releases, "checkout", lambda: BASE)
    monkeypatch.setattr(releases, "git", git)
    monkeypatch.setattr(releases, "ci_passed", lambda sha: False)
    with pytest.raises(releases.UpdateError, match="successful CI"):
        releases.sync(BASE)
    assert [c[0] for c in commands] == ["ls-remote"]
    monkeypatch.setattr(releases, "ci_passed", lambda sha: True)
    monkeypatch.setattr(releases, "descendant", lambda *args: False)
    with pytest.raises(releases.UpdateError, match="diverged"):
        releases.sync(BASE)
    assert not any(c[0]=="update-ref" for c in commands)
    monkeypatch.setattr(releases, "descendant", lambda *args: True)
    assert releases.sync(BASE) == NEXT
    assert commands[-1] == ("update-ref", releases.VERIFIED, NEXT)
    assert not any(c[0] in ("push","pull","reset","checkout","merge") for c in commands)


def test_dirty_or_foreign_checkout_does_not_update(monkeypatch):
    for remote, branch, dirty in (("https://github.com/other/project.git","main",""),
                                  ("https://github.com/"+releases.REPO,"main","M src/example.py"),
                                  ("git@github.com:"+releases.REPO,"dev","")):
        monkeypatch.setattr(releases, "_text", lambda *args: {"remote":remote, "branch":branch, "status":dirty}[args[0]])
        with pytest.raises(releases.UpdateError):
            releases.checkout()


def test_gpu_dependency_update_accepts_installed_cuda_and_checks_numpy(monkeypatch):
    old = {"optional-dependencies": {"gpu": ["torch==2.11.0"]}}
    new = {"optional-dependencies": {"gpu": ["torch==2.11.0", "numpy>=2.3.3,<3"]}}
    packages = {}

    def installed(name):
        if name not in packages:
            raise releases.PackageNotFoundError(name)
        return packages[name]

    monkeypatch.setattr(releases, "version", installed)
    releases._check_environment(old, new)  # CPU-only host
    packages["torch"] = "2.11.0+cu128"
    with pytest.raises(releases.UpdateError, match="missing GPU dependency numpy"):
        releases._check_environment(old, new)
    packages["numpy"] = "2.2.0"
    with pytest.raises(releases.UpdateError, match="incompatible GPU dependency numpy"):
        releases._check_environment(old, new)
    packages["numpy"] = "2.5.5"
    releases._check_environment(old, new)


def test_snapshot_rejects_environment_changes_and_unsafe_paths(tmp_path, monkeypatch):
    config = Path("pyproject.toml").read_text(encoding="utf8")
    monkeypatch.setattr(releases, "_text", lambda *args: '[project]\ndependencies=["unexpected"]')
    with pytest.raises(releases.UpdateError, match="dependency"):
        releases.stage(NEXT, tmp_path)
    monkeypatch.setattr(releases, "_text", lambda *args: config)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("../bad", "x")
    monkeypatch.setattr(releases, "git", lambda *args: data.getvalue())
    with pytest.raises(releases.UpdateError, match="unsafe"):
        releases.stage(NEXT, tmp_path)


def test_switch_holds_all_gates_and_defers_active_work(tmp_path):
    storage = LocalDataLake(tmp_path)
    statuses = {name: SimpleNamespace(cycle_started_at=None) for name in ("research_worker","trading_worker")}
    with ExitStack() as locks:
        assert not host.request_restart(tmp_path, storage, locks, statuses)
        (tmp_path / "switch").touch()
        for operation in ("research-cycle", "paper-trading", "queued-work"):
            with storage.exclusive_operation(operation):
                assert not host.request_restart(tmp_path, storage, locks, statuses)
        statuses["research_worker"].cycle_started_at = 123
        assert not host.request_restart(tmp_path, storage, locks, statuses)
        statuses["research_worker"].cycle_started_at = None
        assert host.request_restart(tmp_path, storage, locks, statuses)
        for operation in ("research-cycle", "paper-trading", "queued-work"):
            with pytest.raises(OperationBusyError), storage.exclusive_operation(operation):
                pass
    with storage.exclusive_operation("paper-trading"):
        pass


@pytest.mark.parametrize("fail", [False, "startup", "handoff"])
def test_managed_handoff_and_startup_fallback(tmp_path, monkeypatch, fail):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    args = ["launch", "--auto-update", "--compute", "cuda", "--port", "8888"]
    launches = []
    monkeypatch.setenv(releases.TOKEN, "test-only")
    monkeypatch.setattr(host, "checkout", lambda: BASE)
    monkeypatch.setattr(host, "verified", lambda current: current)
    monkeypatch.setattr(host, "sync", lambda current: NEXT)
    monkeypatch.setattr(host, "prepare", lambda sha: host.Release(
        sha, tmp_path if sha == NEXT else tmp_path / "base", python=tmp_path / sha / "python"))
    monkeypatch.setattr(host.time, "sleep", lambda *_: None)

    class Child:
        def __init__(self, command, env):
            assert command[-len(args):] == args
            assert releases.TOKEN not in env
            self.channel = Path(env[releases.CHANNEL])
            self.rev = env[releases.REVISION]
            assert command[0] == str(tmp_path / self.rev / "python")
            launches.append(self.rev)
            self.returncode = None
            self.first = True
            if self.rev == NEXT:
                assert env["PYTHONPATH"].startswith(str(tmp_path))
            if fail == "startup" and self.rev == NEXT:
                self.returncode = 1
            else:
                (self.channel / "ready").touch()

        def poll(self):
            if self.returncode is None and not self.first:
                if (self.channel / "switch").exists():
                    self.returncode = 1 if fail == "handoff" else releases.RESTART
                else:
                    self.returncode = 0
            self.first = False
            return self.returncode

    monkeypatch.setattr(host.subprocess, "Popen", Child)
    assert host.run_host(args) == (1 if fail == "handoff" else 0)
    report = tmp_path / "runtime/last-host-failure.txt"
    if fail:
        assert launches == ([BASE] if fail == "handoff" else [BASE, NEXT, BASE])
        details = report.read_text(encoding="utf-8")
        revision = BASE if fail == "handoff" else NEXT
        assert details.endswith(f"{revision[:12]} {fail} failed (exit 1)\n")
        assert "test-only" not in details
    else:
        assert launches == [BASE, NEXT]
        assert not report.exists()


def test_dashboard_reload_is_versioned_and_preserves_active_edits(monkeypatch):
    monkeypatch.delenv(releases.REVISION, raising=False)
    assert release_page("</html>") == "</html>"
    monkeypatch.setenv(releases.REVISION, NEXT)
    page = release_page("</html>")
    assert NEXT[:12] in page and "/api/runtime/release" in page and "if(!edited)" in page
