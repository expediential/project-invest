from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

LOGIN = """<!doctype html><html><meta name="viewport" content="width=device-width,initial-scale=1"><title>Project Invest · Sign in</title>
<body style="background:#101014;color:#f5f3f7;font:16px system-ui;max-width:460px;margin:12vh auto;padding:24px">
<h1>Open your research workspace</h1><p>Enter the operational token configured on your server.</p>
<form id="login"><label>Operational token <input id="token" type="password" required autocomplete="current-password" style="display:block;width:100%;padding:12px;margin:16px 0"></label><button>Sign in</button></form><p id="status" role="status"></p>
<script>document.getElementById('login').onsubmit=async e=>{e.preventDefault();try{const r=await fetch('/api/session',{method:'POST',headers:{Authorization:'Bearer '+document.getElementById('token').value}});if(!r.ok)throw Error('Sign-in failed');location.href='/';}catch(e){document.getElementById('status').textContent=e.message;}};</script></body></html>"""


def install_remote_auth(app, get_container, authorize, cookie_name):
    @app.middleware("http")
    async def protect_remote(request: Request, call_next):
        viewer_request = request.headers.get("X-Invest-Viewer") == "crypto-v1"
        if viewer_request:
            config = get_container(request).settings
            if config.market_data_provider != "binance" or config.execution_mode != "paper":
                return JSONResponse({"detail": "Start the crypto paper host on this port."}, status_code=409)
        if get_container(
            request
        ).settings.remote_auth_required and request.url.path not in {
            "/login",
            "/api/session",
        }:
            try:
                authorize(request)
            except HTTPException:
                return (
                    JSONResponse({"detail": "Sign in required"}, status_code=401)
                    if request.url.path.startswith("/api/")
                    else RedirectResponse("/login", status_code=303)
                )
        response = await call_next(request)
        if viewer_request:
            response.headers["X-Invest-Viewer"] = "crypto-v1"
        if get_container(request).settings.remote_auth_required:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/login", response_class=HTMLResponse)
    def login():
        return HTMLResponse(LOGIN, headers={"Cache-Control": "no-store"})

    @app.post("/api/session")
    def session(request: Request):
        authorize(request)
        if not request.headers.get("Authorization", "").startswith("Bearer "):
            raise HTTPException(
                401, "A bearer token is required to establish a session"
            )
        response = JSONResponse({"authenticated": True})
        response.set_cookie(
            cookie_name,
            get_container(request).settings.api_auth_token.get_secret_value(),
            httponly=True,
            secure=get_container(request).settings.remote_auth_required,
            samesite="strict",
            path="/",
            max_age=43200,
        )
        return response

    @app.delete("/api/session")
    def logout():
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(cookie_name, path="/")
        return response
