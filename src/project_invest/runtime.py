from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Sequence
from contextlib import ExitStack, suppress
from pathlib import Path

import uvicorn

from project_invest.config import Settings, settings
from project_invest.storage.factory import build_storage
from project_invest.services.runtime_supervisor import ManagedProcess
from project_invest.profiles import profile_environment
from project_invest.rie.launch import child_environment
from project_invest.services.market_clock import shared_market_clock
from project_invest.container import build_container
from project_invest.services.universe import resolve_symbols
from project_invest.services.worker import (
    _WorkerStatusReporter,
    BackgroundResearchWorker,
    BackgroundTradingWorker,
)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Project Invest runtime entrypoints.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    api_parser = subparsers.add_parser("api", help="Run the FastAPI control center.")
    api_parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    api_parser.add_argument("--port", default=int(os.getenv("PORT", "8000")), type=int)
    api_parser.add_argument("--reload", action="store_true")
    api_parser.add_argument(
        "--public",
        action="store_true",
        help="Expose the local dashboard through cloudflared in the same command.",
    )

    run_once_parser = subparsers.add_parser(
        "run-once", help="Execute one research cycle."
    )
    run_once_parser.add_argument("--symbols", nargs="*", default=None)

    trade_once_parser = subparsers.add_parser(
        "trade-once", help="Execute one trading cycle."
    )
    trade_once_parser.add_argument("--symbols", nargs="*", default=None)

    launch_parser = subparsers.add_parser(
        "launch",
        help="Start the API, research worker, and trading worker together from one command.",
    )
    launch_parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    launch_parser.add_argument(
        "--port", default=int(os.getenv("PORT", "8000")), type=int
    )
    launch_parser.add_argument(
        "--profile", choices=["default", "crypto"], default="default"
    )
    launch_parser.add_argument(
        "--compute", choices=["auto", "cpu", "full-cpu", "cuda"],
        help="Auto detects working CUDA and uses the allocated CPUs for research.",
    )
    launch_parser.add_argument("--terminal", action="store_true", help="Show worker activity and start the crypto phone viewer.")
    launch_parser.add_argument("--auto-update", action=argparse.BooleanOptionalAction, default=False,
                               help="Check tested GitHub main revisions and restart at an idle boundary.")
    launch_parser.add_argument("--shared-updates", action="store_true",
                               help="Read revisions verified by sync-update in the same checkout.")
    sync_parser = subparsers.add_parser("sync-update", help="Verify GitHub main for a shared cluster checkout.")
    sync_parser.add_argument("--watch", action="store_true", help="Repeat every five minutes until interrupted.")
    launch_parser.add_argument("--viewer", action=argparse.BooleanOptionalAction, default=None,
                               help="Enable or disable the read-only crypto Cloudflare viewer.")
    launch_parser.add_argument(
        "--tunnel-name", help="Existing named Cloudflare tunnel, protected with Access"
    )
    launch_parser.add_argument(
        "--public",
        action="store_true",
        help="Also expose the local dashboard through cloudflared.",
    )

    viewer_parser = subparsers.add_parser("share-crypto", help="Share a read-only overview of the running crypto PC host.")
    viewer_parser.add_argument("--host-port", type=int, default=8000, help="Port used by run-crypto.cmd")
    viewer_parser.add_argument("--lan", action="store_true", help="Serve HTTPS on a private Wi-Fi or VPN interface")
    viewer_parser.add_argument("--address", help="Assigned private IPv4 address to use with --lan")

    worker_parser = subparsers.add_parser(
        "worker", help="Run one continuous research-only or paper-trading loop."
    )
    worker_parser.add_argument("--symbols", nargs="*", default=None)
    worker_parser.add_argument("--interval-seconds", type=int, default=None)
    worker_parser.add_argument(
        "--mode", choices=["research", "trading"], default="research"
    )

    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "sync-update":
        from project_invest.services.host_updates import POLL_SECONDS
        from project_invest.services.releases import UpdateError, checkout, sync, verified
        try:
            while True:
                try:
                    print("Verified release", sync(verified(checkout()), confirm_current=True), flush=True)
                except UpdateError as exc:
                    if not args.watch:
                        parser.error(str(exc))
                    print(f"Host updates | {exc}. Retrying in five minutes.", flush=True)
                if not args.watch:
                    break
                time.sleep(POLL_SECONDS)
        except KeyboardInterrupt:
            pass
        return

    if args.command == "share-crypto":
        from project_invest.api.viewer import run_viewer
        if args.address and not args.lan:
            parser.error("--address requires --lan")
        asyncio.run(run_viewer(args.host_port, args.lan, args.address))
        return

    if args.command == "api":
        run_api(host=args.host, port=args.port, reload=args.reload, public=args.public)
        return

    if args.command == "run-once":
        asyncio.run(run_once(args.symbols))
        return

    if args.command == "trade-once":
        asyncio.run(run_trade_once(args.symbols))
        return

    if args.command == "launch":
        from project_invest.services.host_updates import run_host, update_channel
        from project_invest.services.releases import UpdateError
        if (args.auto_update or args.shared_updates) and update_channel() is None:
            try:
                code = run_host(list(argv) if argv is not None else sys.argv[1:], args.shared_updates)
            except UpdateError as exc:
                print(f"Host updates | {exc}. Starting local code only.", flush=True)
            else:
                if code:
                    raise SystemExit(code)
                return
        launch_stack(
            host=args.host,
            port=args.port,
            public=args.public,
            profile=args.profile,
            compute=args.compute or ("auto" if args.terminal else "cpu"),
            tunnel_name=args.tunnel_name,
            terminal=args.terminal,
            viewer=args.viewer,
        )
        return

    if args.command == "worker":
        asyncio.run(run_worker(args.symbols, args.interval_seconds, args.mode))


def run_api(host: str, port: int, reload: bool = False, public: bool = False) -> None:
    tunnel_process: subprocess.Popen[str] | None = None
    previous_remote_auth = settings.remote_auth_required
    previous_local_auth = os.environ.get("PROJECT_INVEST_AUTO_LOCAL_DASHBOARD_AUTH")
    try:
        if public:
            if not settings.api_auth_token or not _is_loopback_host(host):
                raise RuntimeError(
                    "Remote mode requires a configured token and a loopback origin"
                )
            settings.remote_auth_required = True
            os.environ["PROJECT_INVEST_AUTO_LOCAL_DASHBOARD_AUTH"] = "false"
            if reload:
                raise RuntimeError(
                    "The public tunnel launcher does not support --reload. Start without reload."
                )
            tunnel_process = _spawn_cloudflared_tunnel(port)

        uvicorn.run("project_invest.api.app:app", host=host, port=port, reload=reload,
                    access_log=os.getenv("PROJECT_INVEST_HOST_CONSOLE") != "activity")
    finally:
        _stop_process(tunnel_process)
        settings.remote_auth_required = previous_remote_auth
        if previous_local_auth is None:
            os.environ.pop("PROJECT_INVEST_AUTO_LOCAL_DASHBOARD_AUTH", None)
        else:
            os.environ["PROJECT_INVEST_AUTO_LOCAL_DASHBOARD_AUTH"] = previous_local_auth


def launch_stack(
    host: str,
    port: int,
    public: bool = False,
    profile: str = "default",
    compute: str = "cpu",
    tunnel_name: str | None = None,
    terminal: bool = False,
    viewer: bool | None = None,
) -> None:
    if public and tunnel_name:
        raise ValueError("Choose a named tunnel or a quick tunnel, not both")
    if viewer is None:
        viewer = terminal and profile == "crypto" and not (public or tunnel_name)
    if viewer and (profile != "crypto" or host not in {"127.0.0.1", "localhost"} or public or tunnel_name):
        raise ValueError("The read-only viewer requires a local IPv4 crypto host and its own tunnel.")
    python_executable = sys.executable
    project_root = Path.cwd()
    launch_env = _build_launch_env(project_root)
    runtime_env = {
        **launch_env,
        **profile_environment(profile, compute, project_root),
        "PROJECT_INVEST_RESEARCH_LOOP_ENABLED": "false",
        "PROJECT_INVEST_TRADING_LOOP_ENABLED": "false",
        "PROJECT_INVEST_LIVE_LOOP_ENABLED": "false",
    }
    if terminal:
        runtime_env["PROJECT_INVEST_HOST_CONSOLE"] = "activity"
    if public or tunnel_name:
        if not _is_loopback_host(host):
            raise RuntimeError("Tunnel mode requires a loopback origin host")
        if not settings.api_auth_token:
            raise RuntimeError(
                "Set PROJECT_INVEST_API_AUTH_TOKEN before remote launch; see docs/CRYPTO_COMPUTE.md"
            )
        runtime_env["PROJECT_INVEST_REMOTE_AUTH_REQUIRED"] = "true"
        runtime_env["PROJECT_INVEST_AUTO_LOCAL_DASHBOARD_AUTH"] = "false"
    if _is_loopback_host(host) and not public and not tunnel_name:
        runtime_env.setdefault(
            "PROJECT_INVEST_API_AUTH_TOKEN", secrets.token_urlsafe(32)
        )
        runtime_env["PROJECT_INVEST_AUTO_LOCAL_DASHBOARD_AUTH"] = "true"

    overrides = {
        key.removeprefix("PROJECT_INVEST_").lower(): value
        for key, value in runtime_env.items()
        if key.startswith("PROJECT_INVEST_")
        and key.removeprefix("PROJECT_INVEST_").lower() in Settings.model_fields
    }
    configured = Settings(**overrides)
    if not configured.data_root.is_absolute():
        configured.data_root = project_root / configured.data_root
    storage = build_storage(configured)
    managed = []
    console = None
    if terminal and sys.stdout.isatty():
        try:
            from project_invest.host_console import HostConsole
        except ModuleNotFoundError as exc:
            if exc.name != "rich":
                raise
            print("Using the scrolling terminal display. Install updated project dependencies for the pinned panel.", flush=True)
        else:
            console = HostConsole(configured, port, viewer)
    previous_term_handler = signal.getsignal(signal.SIGTERM)

    def terminate_stack(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate_stack)

    def child(name, arguments, timeout=None):
        def spawn(restarts):
            env = child_environment(
                runtime_env, name, project_root, crypto=profile == "crypto",
                local=_is_loopback_host(host) and not (public or tunnel_name or configured.remote_auth_required),
            )
            process = subprocess.Popen(
                [python_executable, "-m", "project_invest", *arguments],
                env={
                    **env,
                    "PROJECT_INVEST_WORKER_RESTART_COUNT": str(restarts),
                },
                cwd=str(project_root),
                **({
                    "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
                    "text": True, "errors": "replace",
                } if console else {}),
            )
            if console:
                console.follow(name, process.stdout)
            return process

        return ManagedProcess(
            name, spawn, _stop_process, configured.worker_stale_seconds, timeout
        )

    try:
        with storage.exclusive_operation("runtime-stack"), shared_market_clock(runtime_env, profile == "crypto"), ExitStack() as gates:
            _assert_port_available(host, port)
            from project_invest.domain.models import RuntimeComponentState
            from project_invest.services.host_updates import request_restart, update_channel
            from project_invest.services.releases import RESTART, REVISION

            channel = update_channel()
            ready = False

            launcher_status = _WorkerStatusReporter(storage, "launcher")
            launcher_status.publish(RuntimeComponentState.RUNNING)
            heartbeat_due = time.monotonic()
            managed = [
                child("api", ["api", "--host", host, "--port", str(port)]),
                child(
                    "research_worker",
                    ["worker", "--mode", "research"],
                    configured.research_cycle_timeout_seconds,
                ),
                child(
                    "trading_worker",
                    ["worker", "--mode", "trading"],
                    configured.trading_cycle_timeout_seconds,
                ),
            ]
            try:
                if console:
                    console.live.start(refresh=True)
                for process in managed:
                    process.start()
                _wait_for_port(
                    "::1" if host == "::1" else "127.0.0.1", port, timeout_seconds=25.0
                )
                if tunnel_name or public:
                    tunnel = ManagedProcess(
                        "cloudflared",
                        lambda _: _spawn_cloudflared_tunnel(port, tunnel_name),
                        _stop_process,
                    )
                    managed.append(tunnel)
                    tunnel.start()
                if viewer:
                    # tick() starts and retries this optional child independently of trading.
                    managed.append(child("phone_viewer", ["share-crypto", "--host-port", str(port)]))
                    print("Phone viewer | Connecting to Cloudflare...", flush=True)
                print(
                    f"Project Invest stack is live at http://127.0.0.1:{port}/",
                    flush=True,
                )
                print(
                    "Automatic paper checks and research are running. Worker recovery is enabled while this launcher stays open.",
                    flush=True,
                )
                print(
                    f"Paper account | {profile} | Research compute: {configured.compute_mode} | CPU worker budget: {configured.research_processes}",
                    flush=True,
                )
                print(
                    "Completed paper trades wake research; new research wakes a paper check. Ctrl+C stops the stack.",
                    flush=True,
                )
                previous_panel = None
                while True:
                    if time.monotonic() >= heartbeat_due:
                        launcher_status.heartbeat()
                        heartbeat_due = time.monotonic() + 10
                    try:
                        statuses = {
                            item.component: item
                            for item in storage.load_runtime_statuses()
                        }
                        available = True
                    except Exception as exc:
                        print(
                            f"Supervisor cannot read worker status: {exc}", flush=True
                        )
                        statuses, available = {}, False
                    for process in managed:
                        process.tick(
                            statuses.get(process.name), monitor_available=available
                        )
                    if channel:
                        if (channel / "stop").exists():
                            break
                        if not ready and all(
                            name in statuses and statuses[name].started_at >= launcher_status.status.started_at
                            and statuses[name].state.value in ("running", "idle")
                            for name in ("research_worker", "trading_worker")
                        ):
                            (channel / "ready").touch()
                            ready = True
                        if ready and available and request_restart(channel, storage, gates, statuses):
                            raise SystemExit(RESTART)
                    if terminal:
                        panel = _worker_panel(statuses, launcher_status.status.started_at)
                        if channel:
                            state = "waiting for idle" if (channel / "switch").exists() else "automatic updates"
                            panel += f" | {os.getenv(REVISION, '')[:10]} · {state}"
                        if console:
                            console.workers = panel
                            console.live.update(console.render(), refresh=True)
                        elif panel != previous_panel:
                            print(panel, flush=True)
                            previous_panel = panel
                    time.sleep(1.0)
            finally:
                try:
                    with ExitStack() as shutdown:
                        for process in managed:
                            shutdown.callback(process.stop)
                    launcher_status.publish(RuntimeComponentState.STOPPED)
                finally:
                    if console:
                        console.password = ""
                        console.phone = "Stopped"
                        console.workers = "Stopped"
                        console.live.update(console.render(), refresh=True)
                        console.live.stop()
    except KeyboardInterrupt:
        pass
    finally:
        storage.close()
        signal.signal(signal.SIGTERM, previous_term_handler)


async def run_once(symbols: list[str] | None = None) -> None:
    container = build_container(settings)
    try:
        await container.research_lab.run_cycle(symbols or None, execute_trades=False)
    finally:
        container.close()


async def run_trade_once(symbols: list[str] | None = None) -> None:
    container = build_container(settings)
    try:
        await container.trading_lab.run_cycle(symbols or None)
    finally:
        container.close()


async def run_worker(
    symbols: list[str] | None = None,
    interval_seconds: int | None = None,
    mode: str = "research",
) -> None:
    container = build_container(settings)
    resolved_symbols = symbols or resolve_symbols(
        settings.research_symbols,
        settings.use_market_universes,
        settings.market_universes,
    )
    if mode == "trading":
        effective_interval = interval_seconds or settings.trading_loop_seconds
        worker = BackgroundTradingWorker(
            trading_lab=container.trading_lab,
            interval_seconds=effective_interval,
            symbols=resolved_symbols,
            status_repository=container.storage,
        )
    else:
        effective_interval = interval_seconds or settings.research_loop_seconds
        worker = BackgroundResearchWorker(
            research_lab=container.research_lab,
            interval_seconds=effective_interval,
            symbols=resolved_symbols,
            execute_trades=False,
            status_repository=container.storage,
        )
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    ownership = container.storage.exclusive_operation(f"{mode}-worker")
    try:
        ownership.__enter__()
    except BaseException:
        container.close()
        raise
    try:
        await worker.start()
        stop_waiter = asyncio.create_task(stop_event.wait())
        worker_waiter = asyncio.create_task(worker.wait())
        try:
            done, _ = await asyncio.wait(
                [stop_waiter, worker_waiter], return_when=asyncio.FIRST_COMPLETED
            )
            if worker_waiter in done:
                await worker_waiter
                raise RuntimeError("Worker loop stopped unexpectedly")
        finally:
            stop_waiter.cancel()
            worker_waiter.cancel()
            await asyncio.gather(stop_waiter, worker_waiter, return_exceptions=True)
    finally:
        try:
            await worker.stop()
        finally:
            ownership.__exit__(None, None, None)
            container.close()


def _build_launch_env(project_root: Path) -> dict[str, str]:
    env = dict(os.environ)
    # Staged children share the selected source but use the original account directory.
    src_path = str(Path(__file__).resolve().parents[1] if os.getenv("INVEST_UPDATE_CHANNEL") else project_root / "src")
    existing = env.get("PYTHONPATH", "").strip()
    env["PYTHONPATH"] = (
        src_path if not existing else f"{src_path}{os.pathsep}{existing}"
    )
    return env


def _is_loopback_host(host: str) -> bool:
    return host.strip().lower() in {"127.0.0.1", "::1", "localhost"}


def _worker_panel(statuses, launched_at):
    fields = []
    for name, label in (("trading_worker", "Paper trading"), ("research_worker", "Research")):
        status = statuses.get(name)
        description = "awaiting heartbeat"
        if status and status.started_at and status.started_at >= launched_at:
            description = status.state.value
            if status.state.value == "idle" and status.next_cycle_at:
                description += f" until {status.next_cycle_at.astimezone():%H:%M:%S %Z}"
            elif status.state.value == "failed" and status.last_error:
                description += f" ({status.last_error})"
        fields.append(f"{label}: {description}")
    return "  |  ".join(fields)


def cloudflared_path():
    executable = shutil.which("cloudflared")
    if not executable and os.name == "nt":
        for key in ("ProgramFiles(x86)", "ProgramFiles"):
            directory = os.environ.get(key)
            if directory:
                path = Path(directory) / "cloudflared" / "cloudflared.exe"
                if path.is_file():
                    return str(path)
    return executable


def _spawn_cloudflared_tunnel(
    port: int, tunnel_name: str | None = None, *, capture: bool = False
) -> subprocess.Popen[str]:
    executable = cloudflared_path()
    if not executable:
        raise RuntimeError("Install cloudflared on the host. On Windows: winget install --id Cloudflare.cloudflared --exact")
    try:
        return subprocess.Popen(
            [executable, "tunnel", "run", tunnel_name]
            if tunnel_name
            else [executable, "tunnel", "--url", f"http://127.0.0.1:{port}"],
            cwd=str(Path.cwd()),
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.STDOUT if capture else None,
            text=True, encoding="utf-8", errors="replace",
        )
    except FileNotFoundError as exc:
        raise RuntimeError(
            "cloudflared is not installed or not on PATH. Install it first to use --public."
        ) from exc


def _wait_for_port(host: str, port: int, timeout_seconds: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        with suppress(OSError):
            with socket.create_connection((host, port), timeout=1.0):
                return
        time.sleep(0.2)
    raise TimeoutError(f"Timed out waiting for {host}:{port} to accept connections.")


def _assert_port_available(host: str, port: int) -> None:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.bind((host, port))
    except OSError as exc:
        raise RuntimeError(f"Cannot start on {host}:{port}. Stop the older launcher/API using this port, or choose --port with a free port.") from exc


def _stop_process(process: subprocess.Popen[str] | None) -> None:
    if process is None:
        return
    import psutil

    from project_invest.services.runtime_supervisor import owned_descendants

    descendants = owned_descendants(process)
    if process.poll() is None:
        process.terminate()
    for descendant in descendants:
        with suppress(psutil.NoSuchProcess):
            descendant.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    # Windows can reuse a PID between signalling and waiting. wait_procs
    # can then wait on an unrelated process, blocking a clean handoff.
    _, alive = psutil.wait_procs([p for p in descendants if p.is_running()], timeout=3)
    alive = [p for p in alive if p.is_running()]
    for descendant in alive:
        with suppress(psutil.NoSuchProcess):
            descendant.kill()
    _, alive = psutil.wait_procs(alive, timeout=3)
    if any(p.is_running() for p in alive):
        raise RuntimeError(
            "A child compute process could not be stopped; replacement was not started"
        )
