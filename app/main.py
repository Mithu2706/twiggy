"""FastAPI application: the REST API plus the MCP server at /mcp."""

from contextlib import asynccontextmanager

import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from app import config
from app.agent.genie import SessionStore
from app.commerce import CommerceError
from app.db import init_db
from app.mcp_server import RequireBearerToken, create_mcp_server
from app.ratelimit import RateLimiter
from app.routes import auth_routes, chat_routes, eval_routes
from app.seed import seed_if_empty

WEB_PAGE = Path(__file__).parent / "web" / "index.html"
# The page has inline script and style and talks only to its own server.
PAGE_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "connect-src 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
}


async def commerce_error_handler(_request: Request, error: CommerceError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=error.status_code)


def configure_logging() -> None:
    """Show our own INFO logs (the agent logs every tool call). uvicorn only configures its own
    loggers, so without this the agent's lines would be dropped. Does nothing if already set up."""
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("twiggy").setLevel(logging.INFO)
    logging.getLogger("app").setLevel(logging.INFO)


def create_app() -> FastAPI:
    configure_logging()
    config.check_production_settings()  # refuses to start with the placeholder secret
    mcp = create_mcp_server()
    mcp_app = mcp.streamable_http_app()  # a small app with one route: /mcp
    mcp_app.add_middleware(RequireBearerToken)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        init_db()
        seed_if_empty()  # a fresh host starts with an empty database
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)
    app.add_exception_handler(CommerceError, commerce_error_handler)
    app.include_router(auth_routes.router)
    app.include_router(eval_routes.router)
    app.include_router(chat_routes.router)
    app.state.chat_sessions = SessionStore()  # per app, so tests do not share chats
    app.state.chat_limiter = RateLimiter(chat_routes.MESSAGES_PER_MINUTE)
    app.state.eval_limiter = RateLimiter(eval_routes.EVAL_TOKENS_PER_MINUTE)

    @app.get("/", include_in_schema=False)
    def home() -> FileResponse:
        return FileResponse(WEB_PAGE, headers=PAGE_HEADERS)

    @app.get("/health")
    def health() -> dict:
        """For the host's health check. Needs no login and touches nothing."""
        return {"ok": True}

    # Keep this last. Mounted at the root so the URL is exactly /mcp (no redirect).
    app.mount("/", mcp_app)
    return app


app = create_app()
