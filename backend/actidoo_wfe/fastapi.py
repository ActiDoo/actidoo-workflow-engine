# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""
FastAPI Entrypoint
"""

import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from ipaddress import ip_network
from typing import Any, Callable

import meteorjson as orjson
import sentry_sdk
from asgi_correlation_id import CorrelationIdMiddleware
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel

from actidoo_wfe.async_scheduling import clear_task_registry, run_scheduler
from actidoo_wfe.auth.fastapi import router as router_auth
from actidoo_wfe.database import run_migrations, setup_db
from actidoo_wfe.helpers.logging import HTTPAccessLogMiddleware
from actidoo_wfe.helpers.mail import warn_if_mails_are_sent_under_debugger
from actidoo_wfe.helpers.proxy_middleware import ProxyHeadersNetworkMiddleware
from actidoo_wfe.session import SessionMiddleware
from actidoo_wfe.settings import settings
from actidoo_wfe.storage import setup_storage
from actidoo_wfe.testing.utils import in_test
from actidoo_wfe.venusian_scan import run_venusian_scan
from actidoo_wfe.wf.constants import BFF_CONTRACT_VERSION
from actidoo_wfe.wf.exceptions import ClientVersionMismatchError, TaskCannotBeUnassignedException, TaskIsNotInReadyUsertasksException, WorkflowDefinitionMissingError
from actidoo_wfe.wf.fastapi import router as router_wf

print(f"Setting Log-Level to {settings.log_level}")
logging.basicConfig(
    stream=sys.stderr,
    level=settings.log_level,
    format="%(asctime)s\t[%(levelname)s]\t%(message)s",
)
log: logging.Logger = logging.getLogger(__name__)
log.info("FastAPI starting up....")

# Setup Sentry
if settings.sentry_dsn:
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        # Set traces_sample_rate to 1.0 to capture 100%
        # of transactions for performance monitoring.
        # We recommend adjusting this value in production,
        traces_sample_rate=settings.sentry_traces_sample_rate,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """This function allows to execute before and after the app lifetime. It can be used for initialization and proper shutdown."""

    # before app start
    run_migrations(settings=settings)
    engine = setup_db(settings=settings)
    setup_storage(settings)

    clear_task_registry()

    run_venusian_scan()

    # Validate connector configurations (non-blocking)
    from actidoo_wfe.connectors import validate_configured_connectors

    for warning in validate_configured_connectors():
        log.warning("Connector config: %s", warning)

    # Fail fast on data-model actions whose target workflow cannot be loaded — the
    # target can only be checked once every workflow has been scanned. Symmetric to
    # the field-schema validation that already fails at registration time.
    from actidoo_wfe.wf.registry_data_model import data_model_registry
    from actidoo_wfe.wf.service_workflow import can_load_workflow

    action_target_errors = data_model_registry.validate_action_targets(workflow_exists=can_load_workflow)
    if action_target_errors:
        raise ValueError("Invalid data-model action targets:\n  " + "\n  ".join(action_target_errors))

    # Dev/test only: bundled demo data models (wf/testdata) have no migration, so
    # create their tables now that the scan has registered them. Never in prod.
    if settings.show_test_workflows:
        from actidoo_wfe.wf.registry_data_model import create_registered_data_model_tables

        create_registered_data_model_tables(engine)

    warn_if_mails_are_sent_under_debugger()

    task_future = None
    if not in_test():
        task_future = asyncio.create_task(run_scheduler(settings=settings))

    yield

    if task_future is not None:
        task_future.cancel()

    # after app stop
    from actidoo_wfe.helpers.concurrency import stop_executor

    await stop_executor()
    engine.dispose()


class ORJSONRequest(Request):
    async def json(self) -> Any:
        body = await self.body()
        return orjson.loads(body)


class ORJSONResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        return orjson.dumps(content)


class ORJSONRoute(APIRoute):
    def get_route_handler(self) -> Callable:
        original_route_handler = super().get_route_handler()

        async def custom_route_handler(request: Request) -> Response:
            request = ORJSONRequest(request.scope, request.receive)
            return await original_route_handler(request)

        return custom_route_handler


app: FastAPI = FastAPI(
    lifespan=lifespan,
    title="Workflow Engine",
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    default_response_class=ORJSONResponse,
)

app.router.route_class = ORJSONRoute


@app.exception_handler(WorkflowDefinitionMissingError)
async def _workflow_definition_missing_handler(_request: Request, exc: WorkflowDefinitionMissingError) -> JSONResponse:
    # 410 Gone: the workflow definition the client tried to act on is no longer served by
    # any provider. The instance can still be viewed (read-only) but no longer progressed.
    return JSONResponse(
        status_code=410,
        content={
            "detail": str(exc),
            "workflow_name": exc.workflow_name,
            "code": "workflow_definition_missing",
        },
    )


@app.exception_handler(TaskIsNotInReadyUsertasksException)
async def _task_not_submittable_handler(_request: Request, _exc: TaskIsNotInReadyUsertasksException) -> JSONResponse:
    # 403 Forbidden: the task is not one this user may act on right now - it is not
    # ready, not theirs, or theirs only through a delegation they are not using.
    # Deliberately not 404: the caller knows the task exists, they just may not submit it.
    return JSONResponse(
        status_code=403,
        content={
            "detail": "This task cannot be submitted by you.",
            "code": "task_not_submittable",
        },
    )


@app.exception_handler(TaskCannotBeUnassignedException)
async def _task_cannot_be_unassigned_handler(_request: Request, _exc: TaskCannotBeUnassignedException) -> JSONResponse:
    # 409 Conflict: the assignment can no longer be given back - the task has been
    # completed in the meantime, or it was never one that may be handed back.
    # The caller reloads the task instead of retrying.
    return JSONResponse(
        status_code=409,
        content={
            "detail": "This task can no longer be unassigned.",
            "code": "task_cannot_be_unassigned",
        },
    )


@app.exception_handler(ClientVersionMismatchError)
async def _client_version_mismatch_handler(_request: Request, exc: ClientVersionMismatchError) -> JSONResponse:
    # 426 Upgrade Required: the client bundle does not speak this backend's BFF
    # contract (ADR 011). Deliberately not 401 - that would make the SPA start a
    # login redirect instead of telling the user to reload.
    return JSONResponse(
        status_code=426,
        content={
            "detail": str(exc),
            "client_version": exc.client_version,
            "server_contract_version": BFF_CONTRACT_VERSION,
            "code": "client_version_mismatch",
        },
    )

# For local develoment, we need to support CORS. CORS settings can be made in the application settings.
if settings.cors_origins is not None and len(settings.cors_origins) > 0:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=("Content-Disposition",),
    )

# Initialize the ProxyHeadersNetworkMiddleware for accepting X-Forwarded headers
trusted_proxy_networks = []
for network in settings.proxy_trusted_networks:
    try:
        trusted_proxy_networks.append(ip_network(network))
    except ValueError:
        log.warning("Ignoring invalid proxy trusted network '%s'", network)

if trusted_proxy_networks:
    app.add_middleware(
        ProxyHeadersNetworkMiddleware,
        trusted_networks=trusted_proxy_networks,
    )
else:
    log.warning("No valid proxy trusted networks configured; Proxy headers middleware disabled.")

# We need sessions to track the auth status.
app.add_middleware(SessionMiddleware, session_cookie="wfesess")

# The CorrelationIdMiddleware adds a unique ID to each request. If an ID is given in X-Request-ID, it is used, otherwise one is created. It can be used for inter-service tracability.
# We also use it for DBSession handling (SessionLocal)
app.add_middleware(CorrelationIdMiddleware)

# Add our custom access log middleware
app.add_middleware(HTTPAccessLogMiddleware)

# All endpoints should be reachable under settings.api_path + ...
PATH_PREFIX = "" if settings.api_path == "/" else settings.api_path
app.include_router(prefix=PATH_PREFIX + "/auth", router=router_auth)
app.include_router(prefix=PATH_PREFIX + "/wfe", router=router_wf)

# Output Build Version


class VersionResponse(BaseModel):
    git_commit_sha: str
    bff_contract_version: int


@app.router.get(PATH_PREFIX + "/version", name="app_version", response_model=VersionResponse)
def api_version_endpoint(request: Request):
    """The endpoint outputs the git commit of the server build.

    Also carries the BFF contract version, and is deliberately unauthenticated and
    ungated: it is what the SPA polls to notice that its own bundle no longer
    matches the deployed backend (ADR 011). Gating it would make a blocked client
    unable to find out why it is blocked.
    """
    import os

    git_commit_sha = os.environ.get("CI_COMMIT_SHA", "-")
    return VersionResponse(git_commit_sha=git_commit_sha, bff_contract_version=BFF_CONTRACT_VERSION)
