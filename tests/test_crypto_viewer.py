import asyncio
from ipaddress import IPv4Address
import socket
import subprocess
import sys
from types import SimpleNamespace

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from fastapi.testclient import TestClient

from project_invest.api.viewer import create_viewer
from project_invest.api import viewer_tls
from project_invest.api.viewer import _report_tunnel
from project_invest.host_console import HostConsole


def test_connector_receives_only_the_authenticated_loopback_viewer(monkeypatch):
    from project_invest.api import viewer
    child = None
    ports = []
    monkeypatch.setattr(viewer.secrets, "token_urlsafe", lambda _: "session-pass")

    async def host_read(client, path):
        return {"path": path}

    def connector(port, *, capture):
        nonlocal child
        assert capture and port != 8000
        ports.append(port)
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.PIPE, text=True,
        )
        return child

    async def exercise():
        task = asyncio.create_task(viewer.run_viewer(8000))
        try:
            async with asyncio.timeout(10):
                while not ports and not task.done():
                    await asyncio.sleep(0.02)
                async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{ports[0]}", trust_env=False) as client:
                    assert (await client.get("/")).status_code == 401
                    client.auth = ("viewer", "session-pass")
                    assert (await client.get("/api/events")).json() == {"path": "/api/events"}
                    assert (await client.post("/api/trading/run")).status_code == 404
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert child.poll() is not None

    monkeypatch.setattr(viewer, "_host_data", host_read)
    monkeypatch.setattr("project_invest.runtime._spawn_cloudflared_tunnel", connector)
    asyncio.run(exercise())


def test_terminal_distinguishes_assigned_link_from_connected_viewer(capsys):
    address = "https://test-viewer.trycloudflare.com"
    session = "test-only-password"
    def output():
        yield f"INF Your quick Tunnel: {address}"
        pending = capsys.readouterr().out
        assert address in pending and "waiting for connection" in pending and session not in pending
        yield 'ERR Unable to establish connection: dial tcp edge:7844: i/o timeout'
        failure = capsys.readouterr().out
        assert address in failure and "7844" in failure and session not in failure
        yield "INF Registered tunnel connection"
    _report_tunnel(output(), session)
    connected = capsys.readouterr().out
    assert address in connected and session in connected
    console = HostConsole(SimpleNamespace(compute_mode="cuda", research_processes=8), 8021, True)
    for line in connected.splitlines():
        console.record("phone_viewer", line)
    assert console.password == session and address in console.phone
    console.record("phone_viewer", "Phone viewer | Disconnected from Cloudflare.")
    assert console.password == "" and address not in console.phone
    assert all(session not in item for item in console.events)
    fill = "[10:00 UTC] PAPER FILL BUY 0.001 BTC/USDT at 70000"
    console.record("trading_worker", fill)
    for _ in range(7):
        console.record("trading_worker", "NO FILL")
    from rich.console import Console
    display = Console(record=True, width=100)
    display.print(console.render())
    rendered = display.export_text()
    assert fill in rendered and session not in rendered


def test_viewer_only_forwards_configured_reads_without_credentials():
    seen = []

    def host(request):
        seen.append(request)
        return httpx.Response(
            200, json=[{"symbol": "BTC/USDT"}], headers={"X-Invest-Viewer": "crypto-v1"}
        )

    upstream = httpx.AsyncClient(
        base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(host)
    )
    try:
        with TestClient(create_viewer(upstream, "test-pass")) as client:
            for path in ["/", "/api/events"]:
                assert client.get(path).status_code == 401
            assert client.get("/", auth=("viewer", "incorrect")).status_code == 401
            client.auth = ("viewer", "test-pass")
            assert 'data-view="viewer"' in client.get("/").text
            assert (
                client.get("/api/events?limit=9999").json()[0]["symbol"] == "BTC/USDT"
            )
            for path in ["/api/trading/run", "/api/jobs/research", "/api/session"]:
                assert client.post(path).status_code == 404
            assert client.post("/api/events").status_code == 405
            assert client.get("/api/unknown").status_code == 404
            assert len(seen) == 1 and seen[0].url.params["limit"] == "12"
            assert (
                "authorization" not in seen[0].headers
                and "cookie" not in seen[0].headers
            )
            assert client.get("/api/wallets").status_code == 200
            assert client.post("/api/wallets").status_code == 405
            assert client.post("/api/wallets/remove").status_code == 404
            assert client.get("/api/trades?limit=999").status_code == 200
            assert seen[-1].url.params["limit"] == "10"
    finally:
        asyncio.run(upstream.aclose())


def test_private_interface_selection_and_session_identity(tmp_path, monkeypatch):
    assigned = {"Wi-Fi": "10.0.0.2", "VPN": "100.64.1.2", "Public": "8.8.8.8"}
    monkeypatch.setattr(
        viewer_tls.psutil,
        "net_if_addrs",
        lambda: {
            name: [SimpleNamespace(family=socket.AF_INET, address=ip)]
            for name, ip in assigned.items()
        },
    )
    monkeypatch.setattr(
        viewer_tls.psutil,
        "net_if_stats",
        lambda: {name: SimpleNamespace(isup=True) for name in assigned},
    )
    ip = viewer_tls.private_address(None)
    assert ip == IPv4Address("10.0.0.2")
    assert viewer_tls.private_address("100.64.1.2") == IPv4Address("100.64.1.2")
    for invalid in ("0.0.0.0", "8.8.8.8", "10.0.0.3"):
        with pytest.raises(SystemExit):
            viewer_tls.private_address(invalid)
    path, _, fingerprint = viewer_tls.create_certificate(tmp_path, ip)
    cert = x509.load_pem_x509_certificate(path.read_bytes())
    assert cert.extensions.get_extension_for_class(
        x509.SubjectAlternativeName
    ).value.get_values_for_type(x509.IPAddress) == [ip]
    assert cert.fingerprint(hashes.SHA256()).hex(":").upper() == fingerprint


def test_viewer_reports_wrong_or_old_host_unavailable():
    upstream = httpx.AsyncClient(
        base_url="http://127.0.0.1:8000",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"wrong_account": True})
        ),
    )
    try:
        with TestClient(create_viewer(upstream, "test-pass")) as client:
            response = client.get(
                "/api/portfolio/summary", auth=("viewer", "test-pass")
            )
            assert response.status_code == 503 and "wrong_account" not in response.text
    finally:
        asyncio.run(upstream.aclose())
