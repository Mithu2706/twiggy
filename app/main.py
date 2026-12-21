"""FastAPI application: the REST API plus the MCP server at /mcp."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.commerce import CommerceError
from app.db import init_db
from app.mcp_server import RequireBearerToken, create_mcp_server
from app.routes import auth_routes, eval_routes


async def commerce_error_handler(_request: Request, error: CommerceError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=error.status_code)


def create_app() -> FastAPI:
    mcp = create_mcp_server()
    mcp_app = mcp.streamable_http_app()  # a small app with one route: /mcp
    mcp_app.add_middleware(RequireBearerToken)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        init_db()
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)
    app.add_exception_handler(CommerceError, commerce_error_handler)
    app.include_router(auth_routes.router)
    app.include_router(eval_routes.router)
    # TODO(Day 2): the Genie agent and web page routes go here, above the mount.

    # Keep this last. Mounted at the root so the URL is exactly /mcp (no redirect).
    app.mount("/", mcp_app)
    return app


app = create_app()
