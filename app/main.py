"""FastAPI application."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db import init_db
from app.routes import auth_routes, eval_routes


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)
app.include_router(auth_routes.router)
app.include_router(eval_routes.router)
