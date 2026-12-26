import asyncio
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from app import (health, live, routes_admin, routes_auth, routes_auto, routes_backtest, routes_capital, routes_market,
                 routes_fundamentals, routes_me, routes_notify, routes_paper, routes_position, routes_strategy, routes_swaps, routes_ta,
                 routes_decision, routes_iv_hawk, routes_snapshots, routes_leaps, routes_account, routes_trading,
                 routes_plain_paper)
from app.close_quotes import routes as close_quotes_routes
from app.paper_41a import routes as paper_41a_routes
from app.paper_83a import routes as paper_83a_routes
from app.config import get_settings
from app.db import get_engine
from app.errors import validation_handler



@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Background jobs of the web server: forward live prices, and report what is on screen."""
    stop = asyncio.Event()
    tasks = [asyncio.create_task(live.listen(stop)), asyncio.create_task(live.refresh_demand(stop))]
    try:
        yield
    finally:
        stop.set()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="AR Portfolio Bot", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_exception_handler(RequestValidationError, validation_handler)
# Master Chart sends every candle it ran on (8 years of 5-minute candles is ~15 MB of JSON).
app.add_middleware(GZipMiddleware, minimum_size=2000)
app.include_router(routes_auth.router)
app.include_router(routes_me.router)
app.include_router(routes_admin.router)
app.include_router(routes_market.router)
app.include_router(routes_capital.router)
app.include_router(routes_paper.router)
app.include_router(routes_strategy.router)
app.include_router(routes_auto.router)
app.include_router(routes_backtest.router)
app.include_router(routes_swaps.router)
app.include_router(routes_position.router)
app.include_router(routes_fundamentals.router)
app.include_router(routes_ta.router)
app.include_router(routes_decision.router)
app.include_router(routes_snapshots.router)
app.include_router(routes_leaps.router)
app.include_router(routes_iv_hawk.router)
app.include_router(routes_plain_paper.router)
app.include_router(close_quotes_routes.router)
app.include_router(paper_41a_routes.router)
app.include_router(paper_83a_routes.router)
app.include_router(routes_account.router)
app.include_router(routes_trading.router)
app.include_router(routes_notify.router)
app.include_router(live.router)

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@app.middleware("http")
async def same_origin_only(request: Request, call_next):
    """Refuse changes sent from another website (on top of SameSite=Strict cookies)."""
    if request.method not in SAFE_METHODS:
        origin = request.headers.get("origin")
        if origin is not None and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Request refused."}, status_code=403)
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/health")
def api_health() -> JSONResponse:
    result = health.check(get_engine(), get_settings().worker_stale_seconds)
    return JSONResponse(result, status_code=503 if result["status"] == "error" else 200)
