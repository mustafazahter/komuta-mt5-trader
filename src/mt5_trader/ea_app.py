"""The EA listener: a separate, loopback-only HTTP app.

* ``POST /ea/sync`` — the EA's only endpoint (``X-EA-Token`` required).
* ``GET /ea/status`` — seconds since the last EA sync (used by the MT5 watchdog script).
* ``GET /health`` — liveness for the container health check.

This app is never mounted on the bridge port; :func:`serve_ea` refuses non-loopback hosts.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .config import ConfigError, _is_loopback
from .core import Trader

log = logging.getLogger("mt5_trader.ea")
MAX_BODY = 512 * 1024


def create_ea_app(trader: Trader) -> FastAPI:
    app = FastAPI(title="mt5-trader EA listener", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.trader = trader

    @app.get("/health")
    async def health():
        from . import __version__

        return {"ok": True, "stack": "mt5-trader", "version": __version__,
                "mode": trader.settings.effective_mode, "ea_online": trader.ea_online()}

    @app.get("/ea/status")
    async def status():
        return {"ok": True, "ea_online": trader.ea_online(), "last_sync_age_s": trader.last_sync_age(),
                "mode": trader.settings.effective_mode}

    @app.post("/ea/sync")
    async def sync(request: Request):
        expected = trader.settings.ea_token
        supplied = request.headers.get("x-ea-token") or ""
        if not expected or not hmac.compare_digest(supplied.encode(), expected.encode()):
            return JSONResponse({"ok": False, "error": {"code": "unauthorized", "message": "bad X-EA-Token"}},
                                status_code=401)
        raw = await request.body()
        if len(raw) > MAX_BODY:
            return JSONResponse({"ok": False, "error": {"code": "payload_too_large", "message": "body too large"}},
                                status_code=413)
        try:
            body = json.loads(raw)
            response = trader.handle_sync(body)
        except RecursionError:  # absurdly nested JSON: a clean 400, never a 500
            return JSONResponse({"ok": False, "error": {"code": "bad_request", "message": "JSON nested too deeply"}},
                                status_code=400)
        except (ValueError, TypeError) as exc:
            return JSONResponse({"ok": False, "error": {"code": "bad_request", "message": str(exc)[:200]}},
                                status_code=400)
        return response

    return app


async def serve_ea(trader: Trader) -> None:
    """Run the EA listener with uvicorn until cancelled (used as a stack background task)."""
    import uvicorn

    host, port = trader.settings.ea_host, trader.settings.ea_port
    if not _is_loopback(host):
        raise ConfigError("EA listener must bind a loopback address")
    config = uvicorn.Config(create_ea_app(trader), host=host, port=port, log_config=None,
                            access_log=False, lifespan="off")
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]  # the bridge server owns signals
    log.info("EA listener on http://%s:%s (loopback only)", host, port)
    task = asyncio.create_task(server.serve())
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        server.should_exit = True
        try:
            await asyncio.wait_for(task, timeout=5)
        except Exception:
            pass
        raise
