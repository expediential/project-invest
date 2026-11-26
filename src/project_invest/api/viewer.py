"""A separate, password-protected view of the PC's existing crypto paper host."""
import asyncio
import secrets
import shutil
import socket
from typing import Annotated

import httpx
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from project_invest.api.home import render_home


# Only the reads used by the overview. Queries and credentials from the browser
# never go upstream. The viewer has no account token or worker of its own.
READS = {
    "/api/portfolio/summary": {},
    "/api/portfolio/chart": {},
    "/api/events": {"limit": 12},
    "/api/trading/insights": {},
    "/api/strategies/readiness": {},
    "/api/strategies/catalog": {},
    "/api/research/decision-evidence": {},
    "/api/jobs": {"limit": 4},
    "/api/quotes": {},
}


async def _host_data(client, path):
    try:
        response = await client.get(path, params=READS[path], headers={"X-Invest-Viewer": "crypto-v1"})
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
        return render_home("Project Invest Crypto", viewer=True)

    async def read(request: Request):
        return JSONResponse(await _host_data(client, request.url.path))

    for path in READS:
        app.add_api_route(path, read, methods=["GET"])
    return app


async def run_viewer(host_port: int):
    if not shutil.which("cloudflared"):
        raise SystemExit("Install cloudflared first: winget install --id Cloudflare.cloudflared --exact. Then reopen your terminal.")
    from project_invest.runtime import _spawn_cloudflared_tunnel, _stop_process

    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{host_port}", timeout=10, trust_env=False) as client:
        try:
            await _host_data(client, "/api/trading/insights")
        except HTTPException as exc:
            raise SystemExit(exc.detail) from exc
        password = secrets.token_urlsafe(24)
        app = create_viewer(client, password)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(app, access_log=False, proxy_headers=False))
            serving = asyncio.create_task(server.serve(sockets=[listener]))
            tunnel = None
            try:
                while not server.started and not serving.done():
                    await asyncio.sleep(0.05)
                if server.started:
                    tunnel = _spawn_cloudflared_tunnel(listener.getsockname()[1])
                    print("Wait for 'Registered tunnel connection', then open the HTTPS trycloudflare.com link on your phone or laptop.", flush=True)
                    print("If the connector repeatedly times out, check outbound access to Cloudflare on port 7844.", flush=True)
                    print(f"Username: viewer\nSession password: {password}\nCtrl+C closes sharing. Your PC trader keeps running.", flush=True)
                    while not serving.done() and tunnel.poll() is None:
                        await asyncio.sleep(0.5)
                    if tunnel.poll() is not None and not serving.done():
                        raise SystemExit(f"Cloudflare connector exited ({tunnel.returncode}). Run share-crypto.cmd to reconnect.")
            finally:
                server.should_exit = True
                _stop_process(tunnel)
                await serving
