from __future__ import annotations

import os
import socket
import pytest
from pathlib import Path

from project_invest import runtime


def test_shutdown_retires_reused_pids_and_keeps_reparented_children(monkeypatch):
    import psutil
    from types import SimpleNamespace

    stopped = []

    def child(pid, started, running):
        return SimpleNamespace(
            pid=pid, create_time=lambda: started, is_running=lambda: running,
            terminate=lambda: stopped.append((pid, started)),
        )

    current = child(42, 2, True)
    parent = SimpleNamespace(
        pid=10, poll=lambda: None, terminate=lambda: None, wait=lambda timeout: 0,
        _invest_descendants={
            (42, 1): child(42, 1, False),  # PID reused
            (42, 2): current,             # also present in fresh snapshot
            (43, 1): child(43, 1, True),   # still alive after reparenting
        },
    )
    monkeypatch.setattr(psutil, "Process", lambda pid: SimpleNamespace(children=lambda recursive: [current]))
    waited = []

    def wait(procs, timeout):
        waited.extend((p.pid, p.create_time()) for p in procs)
        return procs, []

    monkeypatch.setattr(psutil, "wait_procs", wait)
    runtime._stop_process(parent)
    assert stopped == waited == [(42, 2), (43, 1)]
    assert set(parent._invest_descendants) == set(stopped)


@pytest.mark.parametrize("still_owned", [False, True])
def test_shutdown_rechecks_identity_after_timeout(monkeypatch, still_owned):
    import psutil
    from types import SimpleNamespace

    killed = []
    alive = [True]
    child = SimpleNamespace(is_running=lambda: alive[0], terminate=lambda: None,
                            kill=lambda: killed.append(True))
    parent = SimpleNamespace(poll=lambda: 0, wait=lambda timeout: 0,
                             _invest_descendants={(123, 1): child})

    def wait(procs, timeout):
        alive[0] = still_owned
        return [], procs

    monkeypatch.setattr(psutil, "wait_procs", wait)
    if still_owned:
        with pytest.raises(RuntimeError, match="could not be stopped"):
            runtime._stop_process(parent)
        assert killed == [True]
    else:
        runtime._stop_process(parent)
        assert not killed


def test_occupied_port_rejected_before_workers_start():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        with pytest.raises(RuntimeError, match='Stop the older launcher'):
            runtime._assert_port_available('127.0.0.1', listener.getsockname()[1])


def test_windows_launcher_uses_project_virtual_environment() -> None:
    launcher = Path(__file__).parents[1] / "run-project-invest.cmd"
    content = launcher.read_text(encoding="utf-8")

    assert ".venv\\Scripts\\python.exe" in content
    assert '"%PROJECT_INVEST_PYTHON%" -m project_invest launch' in content
    assert "PROJECT_INVEST_AUTO_LOCAL_DASHBOARD_AUTH" not in content


def test_build_launch_env_prepends_src(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PYTHONPATH", "existing_path")

    env = runtime._build_launch_env(tmp_path)

    assert env["PYTHONPATH"].split(os.pathsep)[0].endswith("src")
    assert "existing_path" in env["PYTHONPATH"]


def test_run_api_with_public_tunnel_starts_and_stops_tunnel(monkeypatch) -> None:
    from pydantic import SecretStr
    monkeypatch.setattr(runtime.settings, 'api_auth_token', SecretStr('test-remote-token'))
    calls: list[str] = []

    class DummyProcess:
        def poll(self):
            return None

        def terminate(self):
            return None

        def wait(self, timeout=None):
            return 0

    dummy_process = DummyProcess()

    monkeypatch.setattr(runtime, "_spawn_cloudflared_tunnel", lambda port: calls.append(f"spawn:{port}") or dummy_process)
    monkeypatch.setattr(runtime.uvicorn, "run", lambda *args, **kwargs: calls.append("uvicorn"))
    monkeypatch.setattr(runtime, "_stop_process", lambda process: calls.append("stop"))

    runtime.run_api(host="127.0.0.1", port=8000, reload=False, public=True)

    assert calls == ["spawn:8000", "uvicorn", "stop"]


@pytest.mark.parametrize("terminal", [False, True])
def test_launch_stack_starts_separate_api_and_worker_processes(monkeypatch, tmp_path: Path, terminal) -> None:
    from project_invest.services import market_clock

    async def sample_epoch():
        return runtime.time.time() - runtime.time.monotonic() + 1681

    monkeypatch.setattr(market_clock, "verified_epoch", sample_epoch)
    spawned: list[list[str]] = []
    spawned_envs: list[dict[str, str] | None] = []

    class DummyProcess:
        def __init__(self, command: list[str]) -> None:
            self.command = command
            self.returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = 0

        def wait(self, timeout=None):
            self.returncode = 0
            return 0

        def kill(self):
            self.returncode = -9

    def fake_popen(command, env=None, cwd=None):
        spawned.append(command)
        spawned_envs.append(env)
        return DummyProcess(command)

    monkeypatch.setattr(runtime.Path, "cwd", lambda: tmp_path)
    monkeypatch.delenv("RIE_CONFIG", raising=False)
    monkeypatch.delenv("INVEST_RIE_DISABLED", raising=False)
    monkeypatch.setenv("RIE_TOKEN", "k"*40)
    (tmp_path / "runtime").mkdir(exist_ok=True)
    (tmp_path / "runtime/rie-local.toml").write_text("approved=true")
    monkeypatch.setattr(runtime.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(runtime, "_wait_for_port", lambda *args, **kwargs: None)
    monkeypatch.setattr(runtime, "_assert_port_available", lambda *args: None)
    monkeypatch.setattr(runtime.sys.stdout, "isatty", lambda: False)
    monkeypatch.setattr(runtime.time, "sleep", lambda seconds: (_ for _ in ()).throw(KeyboardInterrupt()))

    runtime.launch_stack(host="127.0.0.1", port=8000, profile="crypto", terminal=terminal)

    assert len(spawned) == (4 if terminal else 3)
    if terminal:
        assert spawned[3][3:] == ["share-crypto", "--host-port", "8000"]
        assert spawned_envs[1]["PROJECT_INVEST_HOST_CONSOLE"] == "activity"
    assert spawned[0][2] == "project_invest"
    assert spawned[0][3] == "api"
    assert spawned[1][-2:] == ["--mode", "research"]
    assert spawned[2][-2:] == ["--mode", "trading"]
    assert spawned_envs[0]["PROJECT_INVEST_RESEARCH_LOOP_ENABLED"] == "false"
    assert spawned_envs[0]["PROJECT_INVEST_TRADING_LOOP_ENABLED"] == "false"
    assert spawned_envs[0]["INVEST_RIE_AUTOMATIC"] == "1"
    assert all("RIE_TOKEN" not in env and "RIE_CONFIG" not in env for env in spawned_envs[1:])
    assert len({env["PROJECT_INVEST_RUN_CLOCK_FILE"] for env in spawned_envs}) == 1


def test_crypto_windows_command_selects_automatic_compute(monkeypatch):
    launcher = Path(__file__).parents[1] / "run-crypto.cmd"
    assert "launch --profile crypto --terminal --auto-update %*" in launcher.read_text()
    calls = []
    monkeypatch.setattr(runtime, "launch_stack", lambda **kwargs: calls.append(kwargs))
    runtime.main(["launch", "--profile", "crypto", "--terminal"])
    runtime.main(["launch", "--profile", "crypto", "--terminal", "--no-viewer", "--compute", "cpu"])
    assert calls[0]["terminal"] and calls[0]["compute"] == "auto"
    assert calls[1]["viewer"] is False and calls[1]["compute"] == "cpu"
