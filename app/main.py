"""FastAPI application."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.commerce import CommerceError
from app.db import init_db
from app.routes import auth_routes, eval_routes


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


async def commerce_error_handler(_request: Request, error: CommerceError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=error.status_code)


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)
app.add_exception_handler(CommerceError, commerce_error_handler)
app.include_router(auth_routes.router)
app.include_router(eval_routes.router)
