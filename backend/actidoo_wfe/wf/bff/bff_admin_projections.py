# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Operator endpoints for inspecting and repairing projections."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from actidoo_wfe.database import get_db
from actidoo_wfe.helpers import bff_table
from actidoo_wfe.helpers.http import HTTPException
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.bff.bff_admin_schema import (
    GetProjectionFailuresResponse,
    GetProjectionRunsResponse,
    GetProjectionsResponse,
    ProjectionStatusResponse,
    RebuildProjectionRequest,
    RebuildProjectionResponse,
    RetryProjectionRequest,
    RetryProjectionResponse,
)
from actidoo_wfe.wf.bff.deps import get_user_id, require_matching_client_version
from actidoo_wfe.wf.cross_context.imports import require_realm_role
from actidoo_wfe.wf.exceptions import ProjectionNotFoundError, UserMayNotAdministrateThisWorkflowException


def _map_errors():
    try:
        yield
    except UserMayNotAdministrateThisWorkflowException:
        raise HTTPException(status_code=403, detail="Forbidden")
    except ProjectionNotFoundError as error:
        raise HTTPException(status_code=404, detail=f"Projection '{error.name}' not found")


router = APIRouter(
    tags=["data-bff-admin"],
    # Version check first: a stale tab whose session also expired must see the
    # version error, not a 401 that sends it into a login redirect (ADR 011).
    dependencies=[Depends(require_matching_client_version), Depends(require_realm_role("wf-user")), Depends(_map_errors)],
)

ProjectionFailuresQuerySchema = bff_table.get_bff_table_query_schema(
    schema_name="ProjectionFailuresQuerySchema",
    sorting_fields=["last_attempt_at", "pending_since", "attempts"],
    filter_fields=[bff_table.UUidSearchFilterField(name="workflow_instance_id"), bff_table.TextSearchFilterField(name="error")],
    add_global_search_filter=True,
)

ProjectionRunsQuerySchema = bff_table.get_bff_table_query_schema(
    schema_name="ProjectionRunsQuerySchema",
    sorting_fields=["id", "finished_at", "duration_ms"],
    filter_fields=[bff_table.UUidSearchFilterField(name="workflow_instance_id"), bff_table.TextSearchFilterField(name="outcome")],
    add_global_search_filter=True,
)


@router.get("/projections", name="data_bff_admin_get_projections")
def get_projections(db: Annotated[Session, Depends(get_db)], user_id: Annotated[uuid.UUID, Depends(get_user_id)]) -> GetProjectionsResponse:
    """Every projection with its revision, the progress of its rebuild, and what is waiting or failed."""
    return GetProjectionsResponse(projections=[ProjectionStatusResponse.model_validate(status) for status in service_application.admin_list_projections(db, user_id)])


@router.post("/projection_failures", name="data_bff_admin_get_projection_failures")
def get_projection_failures(
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    projection: str,
    bff_table_request_params: Annotated[bff_table.BffTableQuerySchemaBase, Depends(ProjectionFailuresQuerySchema)],  # type: ignore
) -> GetProjectionFailuresResponse:
    """The workflow instances for which the projection gave up, with the error of the last attempt."""
    page = service_application.admin_projection_failures(db, user_id, projection, bff_table_request_params)
    return GetProjectionFailuresResponse(ITEMS=page.items, COUNT=page.count)


@router.post("/projection_runs", name="data_bff_admin_get_projection_runs")
def get_projection_runs(
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    projection: str,
    bff_table_request_params: Annotated[bff_table.BffTableQuerySchemaBase, Depends(ProjectionRunsQuerySchema)],  # type: ignore
) -> GetProjectionRunsResponse:
    """The finished attempts of the projection, as far as the history reaches."""
    page = service_application.admin_projection_runs(db, user_id, projection, bff_table_request_params)
    return GetProjectionRunsResponse(ITEMS=page.items, COUNT=page.count)


@router.post("/retry_projection", name="data_bff_admin_retry_projection")
def retry_projection(db: Annotated[Session, Depends(get_db)], user_id: Annotated[uuid.UUID, Depends(get_user_id)], data: RetryProjectionRequest) -> RetryProjectionResponse:
    """Give the updates that failed their attempts back: of one workflow instance, or of all."""
    return RetryProjectionResponse(retried=service_application.admin_retry_projection(db, user_id, data.projection, data.workflow_instance_id))


@router.post("/rebuild_projection", name="data_bff_admin_rebuild_projection")
def rebuild_projection(db: Annotated[Session, Depends(get_db)], user_id: Annotated[uuid.UUID, Depends(get_user_id)], data: RebuildProjectionRequest) -> RebuildProjectionResponse:
    """Have the rows of the projection built anew for every workflow instance."""
    return RebuildProjectionResponse(started=service_application.admin_rebuild_projection(db, user_id, data.projection))
