"""Compose the reference API, engine, and HTTP error boundary."""

import logging
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint

from examples.task_api.errors import problem, validation_error
from examples.task_api.routes import project_routes
from examples.task_api.schemas import Health, Problem

_LOG = logging.getLogger(__name__)


def _operation_name(route: APIRoute) -> str:
    return route.name


def _problem_responses() -> dict[int | str, dict[str, Any]]:
    responses: dict[int | str, dict[str, Any]] = {
        code: {
            "description": HTTPStatus(code).phrase,
            "content": {
                "application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}
            },
        }
        for code in (400, 401, 403, 404, 405, 409, 415, 422, 500, 503)
    }
    responses[401]["headers"] = {
        "WWW-Authenticate": {"required": True, "schema": {"type": "string", "const": "Bearer"}}
    }
    return responses


def create_app() -> FastAPI:
    database_url = os.environ["TASK_API_DB_URL"]
    jwt_key = os.environ["TASK_API_JWT_KEY"]
    dummy_hash = os.environ["TASK_API_DUMMY_HASH"]
    engine = create_engine(
        database_url,
        hide_parameters=True,
        pool_size=3,
        max_overflow=1,
        pool_timeout=3,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 2, "options": "-c timezone=UTC"},
    )
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="Task API",
        version="1.0.0",
        lifespan=lifespan,
        generate_unique_id_function=_operation_name,
        responses=_problem_responses(),
    )
    app.openapi_version = "3.1.0"
    generated_openapi = app.openapi

    def openapi_with_problem() -> dict[str, Any]:
        document = generated_openapi()
        document["components"]["schemas"]["Problem"] = Problem.model_json_schema()
        return document

    app.openapi = openapi_with_problem  # type: ignore[method-assign]

    def db_session() -> Iterator[Session]:
        with sessions() as session:
            yield session

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, error: HTTPException) -> Response:
        return problem(error.status_code, error.headers)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(_: Request, error: SQLAlchemyError) -> Response:
        request_id = str(uuid4())
        _LOG.error(
            "Database operation failed (%s), request_id=%s", type(error).__name__, request_id
        )
        return problem(500, {"X-Request-ID": request_id})

    app.add_exception_handler(RequestValidationError, validation_error)

    @app.middleware("http")
    async def check_media(request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method in {"POST", "PUT", "PATCH"} and request.url.path.startswith("/v1/"):
            media = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if media != "application/json":
                return problem(415)
        return await call_next(request)

    @app.get("/health/live")
    def liveness() -> Health:
        return Health(status="ok")

    @app.get("/health/ready", response_model=Health)
    def readiness() -> Health | Response:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return problem(503)
        return Health(status="ok")

    app.include_router(project_routes(db_session, jwt_key, dummy_hash))
    return app
