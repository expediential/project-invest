import asyncio

import httpx
from fastapi.testclient import TestClient

from project_invest.api.viewer import create_viewer


def test_viewer_only_forwards_configured_reads_without_credentials():
    seen = []

    def host(request):
        seen.append(request)
        return httpx.Response(200, json=[{"symbol": "BTC/USDT"}], headers={"X-Invest-Viewer": "crypto-v1"})

    upstream = httpx.AsyncClient(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(host))
    try:
        with TestClient(create_viewer(upstream, "test-pass")) as client:
            for path in ["/", "/api/events"]:
                assert client.get(path).status_code == 401
            assert client.get("/", auth=("viewer", "incorrect")).status_code == 401
            client.auth = ("viewer", "test-pass")
            assert 'data-view="viewer"' in client.get("/").text
            assert client.get("/api/events?limit=9999").json()[0]["symbol"] == "BTC/USDT"
            for path in ["/api/trading/run", "/api/jobs/research", "/api/session"]:
                assert client.post(path).status_code == 404
            assert client.post("/api/events").status_code == 405
            assert client.get("/api/unknown").status_code == 404
            assert len(seen) == 1 and seen[0].url.params["limit"] == "12"
            assert "authorization" not in seen[0].headers and "cookie" not in seen[0].headers
    finally:
        asyncio.run(upstream.aclose())


def test_viewer_reports_wrong_or_old_host_unavailable():
    upstream = httpx.AsyncClient(base_url="http://127.0.0.1:8000",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"wrong_account": True})))
    try:
        with TestClient(create_viewer(upstream, "test-pass")) as client:
            response = client.get("/api/portfolio/summary", auth=("viewer", "test-pass"))
            assert response.status_code == 503 and "wrong_account" not in response.text
    finally:
        asyncio.run(upstream.aclose())
