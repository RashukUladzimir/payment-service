from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from .db import open_database
from .routes.errors import http_error, internal_error, validation_error
from .routes.payments import router
from .settings import settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.api_key = settings.api_key.get_secret_value().encode()
    engine, app.state.sessions = open_database()
    try:
        yield
    finally:
        await engine.dispose()


app = FastAPI(title="Payment Service", lifespan=lifespan)
app.add_exception_handler(HTTPException, http_error)
app.add_exception_handler(RequestValidationError, validation_error)
app.add_exception_handler(Exception, internal_error)
app.include_router(router)


if __name__ == "__main__":
    uvicorn.run(app, host=settings.api_host, port=settings.api_port)
