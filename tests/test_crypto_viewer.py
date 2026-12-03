import asyncio
from ipaddress import IPv4Address
import socket
from types import SimpleNamespace

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from fastapi.testclient import TestClient

from project_invest.api.viewer import create_viewer
from project_invest.api import viewer_tls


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
