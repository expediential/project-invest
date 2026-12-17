"""A separate, password-protected view of the PC's existing crypto paper host."""
import asyncio
import re
import secrets
import socket
from tempfile import TemporaryDirectory
from pathlib import Path
from typing import Annotated
from uuid import UUID

import httpx
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from project_invest.api.home import render_home
from project_invest.api.release_ui import release_page
from project_invest.api.schemas import TargetQuery


# Only the reads used by the overview. Queries and credentials from the browser
# never go upstream. The viewer has no account token or worker of its own.
READS = {
    "/api/runtime/release": {},
    "/api/portfolio/summary": {},
    "/api/portfolio/chart": {},
    "/api/events": {"limit": 12},
    "/api/trading/insights": {},
    "/api/strategies/readiness": {},
    "/api/strategies/catalog": {},
    "/api/research/decision-evidence": {},
    "/api/jobs": {"limit": 4},
    "/api/quotes": {},
    "/api/market/automatic-targets": {},
    "/api/wallets": {},
    "/api/trades": {"limit": 10},
}


async def _host_data(client, path, params=None):
    try:
        response = await client.get(path, params=READS[path] if params is None else params, headers={"X-Invest-Viewer": "crypto-v1"},
                                    timeout=55 if path == "/api/market/target-frequency" else 25 if path == "/api/wallets" else 10)
        if params is not None and response.headers.get("X-Invest-Viewer") == "crypto-v1" and response.status_code in (404, 422, 503):
            raise HTTPException(response.status_code, response.json().get("detail", "Estimate unavailable."))
        response.raise_for_status()
        if response.headers.get("X-Invest-Viewer") != "crypto-v1":
            raise ValueError("Unrecognized host")
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "Crypto host unavailable. Start the updated run-crypto.cmd on the PC.") from exc


def create_viewer(client: httpx.AsyncClient, password: str) -> FastAPI:
    def sign_in(credentials: Annotated[HTTPBasicCredentials, Depends(HTTPBasic())]):
        if credentials.username != "viewer" or not secrets.compare_digest(credentials.password.encode(), password.encode()):
            raise HTTPException(401, "Viewer sign-in required", headers={"WWW-Authenticate": 'Basic realm="Project Invest"'})

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(sign_in)])

    @app.middleware("http")
    async def private_responses(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/", response_class=HTMLResponse)
    def dashboard():
        return release_page(render_home("Project Invest Crypto", viewer=True))

    async def read(request: Request):
        return JSONResponse(await _host_data(client, request.url.path))

    @app.get("/api/market/target-frequency")
    async def target_frequency(query: Annotated[TargetQuery, Query()]):
        return await _host_data(client, "/api/market/target-frequency", query.model_dump(mode="json", exclude_none=True))

    @app.get("/api/market/target-result")
    async def target_result(forecast_id: UUID):
        return await _host_data(client, "/api/market/target-result", {"forecast_id": str(forecast_id)})

    for path in READS:
        app.add_api_route(path, read, methods=["GET"])
    return app


def _report_tunnel(output, password):
    url = None
    registered = announced = False
    last_error = None
    for line in output:
        match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com\b", line, re.IGNORECASE)
        if match and match.group() != url:
            url = match.group()
            if not registered:
                print(f"Phone viewer | URL assigned, waiting for connection | {url}", flush=True)
        if "Registered tunnel connection" in line:
            registered = True
            last_error = None
        elif "connection terminated" in line.lower() or "failed to serve tunnel connection" in line.lower():
            if announced:
                print(f"Phone viewer | Reconnecting | {url}", flush=True)
            registered = announced = False
        if registered and url and not announced:
            print(f"Phone viewer | Connected | {url}\nUsername: viewer\nSession password: {password}", flush=True)
            announced = True
        elif not registered:
            lower = line.lower()
            if "failed to request quick tunnel" in lower:
                detail = "Cloudflare could not assign a public URL"
            elif ("7844" in lower or "quic" in lower) and any(word in lower for word in ("error", "failed", "timeout")):
                detail = "Cannot reach Cloudflare on port 7844"
            elif "lookup " in lower and ("error" in lower or "failed" in lower or "timeout" in lower):
                detail = "Cloudflare DNS lookup failed"
            else:
                continue
            if detail != last_error:
                print(f"Phone viewer | {detail}. Retrying" + (f" | {url}" if url else ""), flush=True)
                last_error = detail
    return last_error


async def run_viewer(host_port: int, lan=False, address=None):
    from project_invest.runtime import _spawn_cloudflared_tunnel, _stop_process

    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{host_port}", timeout=10, trust_env=False) as client:
        try:
            await _host_data(client, "/api/trading/insights")
        except HTTPException as exc:
            raise SystemExit(exc.detail) from exc
        password = secrets.token_urlsafe(24)
        app = create_viewer(client, password)
        if lan:
            from project_invest.api.viewer_tls import private_address, create_certificate
            ip = private_address(address)
            with TemporaryDirectory(prefix="invest-viewer-") as directory, socket.socket() as listener:
                listener.bind((str(ip), 0))
                cert, key, fingerprint = create_certificate(Path(directory), ip)
                server = uvicorn.Server(uvicorn.Config(app, access_log=False, proxy_headers=False,
                                                       ssl_certfile=str(cert), ssl_keyfile=str(key)))
                print(f"Phone viewer: https://{ip}:{listener.getsockname()[1]}/\n"
                      f"Certificate SHA-256: {fingerprint}\nUsername: viewer\nSession password: {password}\n"
                      "On the same private network, verify the certificate fingerprint before signing in. Ctrl+C stops sharing.", flush=True)
                await server.serve(sockets=[listener])
            return
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(app, access_log=False, proxy_headers=False))
            serving = asyncio.create_task(server.serve(sockets=[listener]))
            tunnel = None
            reporting = None
            try:
                while not server.started and not serving.done():
                    await asyncio.sleep(0.05)
                if server.started:
                    try:
                        tunnel = _spawn_cloudflared_tunnel(listener.getsockname()[1], capture=True)
                    except (OSError, RuntimeError) as exc:
                        raise SystemExit(f"Phone viewer | Offline | {exc}") from exc
                    print("Phone viewer | Waiting for Cloudflare registration...", flush=True)
                    reporting = asyncio.create_task(asyncio.to_thread(_report_tunnel, tunnel.stdout, password))
                    await asyncio.wait((serving, reporting), return_when=asyncio.FIRST_COMPLETED)
                    if not serving.done():
                        reason = reporting.result() or "Disconnected from Cloudflare"
                        raise SystemExit(f"Phone viewer | Offline | {reason}")
            finally:
                server.should_exit = True
                _stop_process(tunnel)
                if reporting is not None:
                    await reporting
                    tunnel.stdout.close()
                await serving
