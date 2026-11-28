# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import logging
import os
import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from actidoo_wfe.database import get_db
from actidoo_wfe.helpers import bff_table, http
from actidoo_wfe.helpers.http import streaming_response_with_filecontent
from actidoo_wfe.helpers.schema import PaginatedDataSchema
from actidoo_wfe.wf import service_application, views
from actidoo_wfe.wf.bff import tables
from actidoo_wfe.wf.bff.bff_admin_schema import (
    AssignUserRequest,
    CancelWorkflowInstanceRequest,
    CancelWorkflowInstanceResponse,
    DeleteWorkflowInstanceRequest,
    DeleteWorkflowInstanceResponse,
    DownloadAttachmentRequest,
    ExecuteErroneousTaskRequest,
    GetAllTasksResponse,
    GetAllUsersResponse,
    GetAllWorkflowInstancesResponse,
    GetNumberRangeAllocationsResponse,
    GetNumberRangesResponse,
    GetProjectionFailuresResponse,
    GetProjectionRunsResponse,
    GetProjectionsResponse,
    GetSingleTaskResponse,
    GetSystemInformationResponse,
    GetUserDetailRequest,
    GetUserDetailResponse,
    NumberRangeSummaryResponse,
    ProjectionStatusResponse,
    RebuildProjectionRequest,
    RebuildProjectionResponse,
    ReplaceTaskDataRequest,
    RetryProjectionRequest,
    RetryProjectionResponse,
    SearchUsersRequest,
    SearchUsersResponse,
    SearchUsersResponseItem,
    SetUserDelegationsRequest,
    UnassignUserRequest,
)
from actidoo_wfe.wf.bff.deps import get_user, get_user_id, require_matching_client_version
from actidoo_wfe.wf.constants import RetryOutcome
from actidoo_wfe.wf.cross_context.imports import require_realm_role
from actidoo_wfe.wf.exceptions import (
    DataModelForbiddenError,
    DataModelNotFoundError,
    ProjectionNotFoundError,
    TaskIsNotErroneousException,
    UserMayNotAdministrateThisWorkflowException,
    UserMayNotAdministrateUsersException,
    WorkflowInstanceAlreadyFinishedException,
    WorkflowInstanceBusyException,
)
from actidoo_wfe.wf.models import DataProjectionRun, DataProjectionState, WorkflowUser
from actidoo_wfe.wf.service_user import search_users
from actidoo_wfe.wf.types import Attachment, ReducedWorkflowInstanceResponse, WorkflowInstanceRepresentation, WorkflowInstanceTaskAdminRepresentation, WorkflowStateResponse

log = logging.getLogger(__name__)

router = APIRouter(
    # fine-grained authorization in functions
    # Version check first: a stale tab whose session also expired must see the
    # version error, not a 401 that sends it into a login redirect (ADR 011).
    dependencies=[Depends(require_matching_client_version), Depends(require_realm_role("wf-user"))],
    tags=["wfe-bff-admin"],
)


AdminWorkflowInstanceTasksBffTableQuerySchema = bff_table.get_bff_table_query_schema(
    schema_name="AdminWorkflowInstanceTasksBffTableQuerySchema",
    sorting_fields=[
        "id",
        "name",
        "title",
        "created_at",
        "completed_at",
        "state_ready",
        "state_completed",
        "state_error",
        "state_cancelled",
        "workflow_instance___id",
        "workflow_instance___title",
        "workflow_instance___subtitle",
        "lane",
        "sort",
        "assigned_user___full_name",
        "assigned_delegate_user___full_name",
    ],
    filter_fields=[
        bff_table.UUidSearchFilterField(name="id"),
        bff_table.TextSearchFilterField(name="name"),
        bff_table.TextSearchFilterField(name="title"),
        bff_table.DatetimeSearchFilterField(name="created_at"),
        bff_table.DatetimeSearchFilterField(name="completed_at"),
        bff_table.BooleanFilterField(name="state_ready"),
        bff_table.BooleanFilterField(name="state_completed"),
        bff_table.BooleanFilterField(name="state_error"),
        bff_table.BooleanFilterField(name="state_cancelled"),
        bff_table.UUidSearchFilterField(name="workflow_instance___id"),
        bff_table.TextSearchFilterField(name="workflow_instance___title"),
        bff_table.TextSearchFilterField(name="workflow_instance___subtitle"),
        bff_table.TextSearchFilterField(name="lane"),
        bff_table.TextSearchFilterField(name="assigned_user___full_name"),
        bff_table.TextSearchFilterField(name="assigned_delegate_user___full_name"),
        bff_table.BooleanFilterField(name="workflow_instance___is_completed"),
    ],
    add_global_search_filter=True,
)


NumberRangeAllocationsBffTableQuerySchema = bff_table.get_bff_table_query_schema(
    schema_name="NumberRangeAllocationsBffTableQuerySchema",
    sorting_fields=["scope_key", "value", "formatted", "created_at"],
    filter_fields=[
        bff_table.TextSearchFilterField(name="scope_key"),
        bff_table.TextSearchFilterField(name="formatted"),
        bff_table.UUidSearchFilterField(name="workflow_instance_id"),
    ],
    add_global_search_filter=True,
)


@router.post("/all_tasks", name="bff_admin_get_all_tasks")
def get_all_tasks(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    bff_table_request_params: Annotated[
        bff_table.BffTableQuerySchemaBase,
        Depends(AdminWorkflowInstanceTasksBffTableQuerySchema),
    ],  # type: ignore
) -> GetAllTasksResponse:
    """
    Retrieve all tasks with pagination for the given user.

    This endpoint allows users to fetch a paginated list of tasks based on the
    provided request parameters. All users can access this endpoint, but for
    'non-admin and non-wf-owner' users, the task list will be empty.
    The request should contain valid filtering and sorting criteria.

    Args:
        db (Session): The database session dependency for querying the database.
        user (WorkflowUser): The authenticated user requesting the task data.
        bff_table_request_params (BffTableQuerySchemaBase): Parameters for
            pagination and filtering of tasks.

    Returns:
        GetAllTasksResponse: A response containing the paginated list of tasks.
    """

    tasks: PaginatedDataSchema[WorkflowInstanceTaskAdminRepresentation] = service_application.bff_admin_get_all_tasks(
        db=db,
        user_id=user.id,
        read_page=tables.offset_page(bff_table_request_params),
    )

    return GetAllTasksResponse.model_validate(tasks)


@router.post("/statistics_information", name="bff_admin_get_statistics_information")
def get_statistic_information(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> ReducedWorkflowInstanceResponse:
    """
    Used by the Frontend Graph and similar to "all_workflow_instances",
    but without the function get_paginated_data() in `views.py`,
    because this caused high loading times, which were unacceptable for the Graph.
    """
    result = service_application.admin_get_statistics_graph_timestamps(db=db, user_id=user.id)
    return result


AdminWorkflowInstancesBffTableQuerySchema = bff_table.get_bff_table_query_schema(
    schema_name="AdminWorkflowInstancesBffTableQuerySchema",
    sorting_fields=[
        "id",
        "name",
        "title",
        "subtitle",
        "created_at",
        "is_completed",
        "has_task_in_error_state",
        "created_by___full_name",
    ],
    filter_fields=[
        bff_table.UUidSearchFilterField(name="id"),
        bff_table.TextSearchFilterField(name="name"),
        bff_table.TextSearchFilterField(name="title"),
        bff_table.TextSearchFilterField(name="subtitle"),
        bff_table.TextSearchFilterField(name="created_by___full_name"),
        bff_table.DatetimeSearchFilterField(name="created_at"),
        bff_table.BooleanFilterField(name="is_completed"),
        bff_table.BooleanFilterField(name="has_task_in_error_state"),
    ],
    add_global_search_filter=True,
)


AdminWorkflowUsersBffTableQuerySchema = bff_table.get_bff_table_query_schema(
    schema_name="AdminWorkflowUsersBffTableQuerySchema",
    sorting_fields=[
        "id",
        "username",
        "email",
        "first_name",
        "last_name",
        "full_name",
        "created_at",
        "is_service_user",
    ],
    filter_fields=[
        bff_table.UUidSearchFilterField(name="id"),
        bff_table.TextSearchFilterField(name="username"),
        bff_table.TextSearchFilterField(name="email"),
        bff_table.TextSearchFilterField(name="first_name"),
        bff_table.TextSearchFilterField(name="last_name"),
        bff_table.TextSearchFilterField(name="full_name"),
        bff_table.BooleanFilterField(name="is_service_user"),
        bff_table.TextSearchFilterField(name="roles"),
    ],
    add_global_search_filter=True,
)


@router.post("/all_workflow_instances", name="bff_admin_get_all_workflow_instances")
def get_all_workflow_instances(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    bff_table_request_params: Annotated[
        bff_table.BffTableQuerySchemaBase,
        Depends(AdminWorkflowInstancesBffTableQuerySchema),
    ],  # type: ignore
) -> GetAllWorkflowInstancesResponse:
    """
    Retrieve all workflow instances with pagination for the given user.

    This endpoint allows users to fetch a paginated list of workflow instances
    based on the provided request parameters. All users can access this endpoint,
    but for 'non-admin and non-wf-owner' users, the list of workflow instances will be empty.
    The request should contain valid filtering and sorting criteria.

    Args:
        db (Session): The database session dependency for querying the database.
        user (WorkflowUser): The authenticated user requesting the workflow instance data.
        bff_table_request_params (BffTableQuerySchemaBase): Parameters for pagination
            and filtering of workflow instances.

    Returns:
        GetAllWorkflowInstancesResponse: A response containing the paginated list of
            workflow instances.
    """
    tasks: PaginatedDataSchema[WorkflowInstanceRepresentation] = service_application.bff_admin_get_all_workflow_instances(
        db=db,
        user_id=user.id,
        read_page=tables.offset_page(bff_table_request_params),
    )

    return GetAllWorkflowInstancesResponse.model_validate(tasks)


@router.post("/all_users", name="bff_admin_get_all_users")
def get_all_users(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    bff_table_request_params: Annotated[
        bff_table.BffTableQuerySchemaBase,
        Depends(AdminWorkflowUsersBffTableQuerySchema),
    ],  # type: ignore
) -> GetAllUsersResponse:
    try:
        users = service_application.bff_admin_get_all_users(
            db=db,
            user_id=user.id,
            read_page=tables.offset_page(bff_table_request_params),
        )
    except UserMayNotAdministrateUsersException:
        raise HTTPException(status_code=403)
    return GetAllUsersResponse.model_validate(users)


@router.post("/user_detail", name="bff_admin_get_user_detail")
def get_user_detail(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    req_data: Annotated[GetUserDetailRequest, Body()],
) -> GetUserDetailResponse:
    try:
        detail = service_application.admin_get_user_detail(
            db=db,
            admin_user_id=user.id,
            target_user_id=req_data.user_id,
        )
    except UserMayNotAdministrateUsersException:
        raise HTTPException(status_code=403)
    except ValueError:
        raise HTTPException(status_code=404)
    return GetUserDetailResponse.model_validate(detail)


@router.post("/set_user_delegations", name="bff_admin_set_user_delegations")
def set_user_delegations(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    req_data: Annotated[SetUserDelegationsRequest, Body()],
) -> GetUserDetailResponse:
    try:
        detail = service_application.admin_set_user_delegations(
            db=db,
            admin_user_id=user.id,
            principal_user_id=req_data.user_id,
            delegations=[(d.delegate_user_id, d.valid_until) for d in req_data.delegations],
        )
    except UserMayNotAdministrateUsersException:
        raise HTTPException(status_code=403)
    except ValueError:
        raise HTTPException(status_code=404)
    return GetUserDetailResponse.model_validate(detail)


@router.post("/replace_task_data", name="bff_admin_replace_task_data")
def replace_task_data(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    req_data: Annotated[ReplaceTaskDataRequest, Body()],
) -> GetSingleTaskResponse:

    try:
        service_application.admin_replace_task_data(
            db=db,
            user_id=user.id,
            task_id=req_data.task_id,
            task_data=req_data.data,
        )
        task = service_application.admin_get_single_task(db=db, user_id=user.id, task_id=req_data.task_id)
        return GetSingleTaskResponse.model_validate(dict(task=task))
    except UserMayNotAdministrateThisWorkflowException:
        log.warning(f"User {user.username} is not allowed to call replace_task_data for task_id {req_data.task_id}")
        raise HTTPException(status_code=403)


def _conflict(code: str, detail: str, **extra) -> JSONResponse:
    """409 with a machine-readable ``code`` the frontend turns into a message."""
    return JSONResponse(status_code=409, content={"detail": detail, "code": code, **extra})


@router.post("/execute_erroneous_task", name="bff_admin_execute_erroneous_task")
def execute_erroneous_task(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    req_data: Annotated[ExecuteErroneousTaskRequest, Body()],
) -> GetAllTasksResponse:
    """Re-runs an erroneous task.

    Four outcomes are 409 rather than 200, each with its own ``code``: the step
    failed again (``task_failed_again``), the step ran but a later one failed
    (``follow_up_task_failed``), the task is no longer in error because an
    earlier request completed it (``task_not_erroneous``), or another request
    still holds the instance, typically a service task waiting on an external
    system (``workflow_instance_busy``). The first two carry the task list in
    the body like the success case.
    """

    try:
        workflow_instance_id, outcome = service_application.admin_execute_erroneous_task(
            db=db,
            user_id=user.id,
            task_id=req_data.task_id,
        )
    except UserMayNotAdministrateThisWorkflowException:
        log.warning(f"User {user.username} is not allowed to call execute_erroneous_task for task_id {req_data.task_id}")
        raise HTTPException(status_code=403)
    except TaskIsNotErroneousException:
        return _conflict("task_not_erroneous", "This task is not in error and cannot be re-run.")
    except WorkflowInstanceBusyException as error:
        return _conflict(
            "workflow_instance_busy",
            "Another request is still working on this workflow instance.",
            workflow_instance_id=str(error.workflow_instance_id),
        )

    tasks = service_application.bff_admin_get_all_tasks(
        db=db,
        user_id=user.id,
        read_page=tables.offset_page(AdminWorkflowInstanceTasksBffTableQuerySchema.validate(
            {"f_workflow_instance_id": str(workflow_instance_id)},
        )),
    )
    response = GetAllTasksResponse.model_validate(tasks)

    # Answered without raising so the request still commits and the new stack
    # trace is stored.
    if outcome is RetryOutcome.TASK_FAILED:
        return _conflict("task_failed_again", "The task failed again.", **response.model_dump(mode="json"))
    if outcome is RetryOutcome.FOLLOW_UP_FAILED:
        return _conflict(
            "follow_up_task_failed",
            "The task ran, but a later step of the workflow failed.",
            **response.model_dump(mode="json"),
        )

    return response


@router.post("/download_attachment", name="bff_admin_download_attachment")
def download_attachment(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: DownloadAttachmentRequest,
) -> Response:
    try:
        attachment: Attachment = service_application.admin_download_attachment(
            db=db,
            user_id=user.id,
            task_id=reqdata.task_id,
            hash=reqdata.hash,
        )
    except UserMayNotAdministrateThisWorkflowException:
        log.warning(f"User {user.username} is not allowed to call download_attachment for task_id {reqdata.task_id}")
        raise HTTPException(status_code=403)

    return streaming_response_with_filecontent(
        binary=attachment.data,
        filename=attachment.filename,
        mimetype=attachment.mimetype,
    )


@router.post("/search_wf_users", name="bff_admin_search_wf_users")
def search_wf_users(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    search_options: SearchUsersRequest,
) -> SearchUsersResponse:

    options = search_users(
        db=db,
        search=search_options.search,
        include_value=search_options.include_value,
    )

    return SearchUsersResponse(
        options=[
            SearchUsersResponseItem(
                value=option.id,
                label=f"{option.first_name} {option.last_name} ({option.username})",
            )
            for option in options
        ],
    )


# assign user


@router.post("/assign_task", name="bff_admin_assign_task")
def assign_user(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: AssignUserRequest,
) -> GetSingleTaskResponse:
    try:
        service_application.admin_assign_task_to_user_without_checks(
            db=db,
            admin_user_id=user.id,
            assign_to_user_id=reqdata.user_id,
            task_id=reqdata.task_id,
            remove_roles=False,
        )
        task = views.admin_get_single_task(db=db, task_id=reqdata.task_id)
        return GetSingleTaskResponse.model_validate(dict(task=task))
    except UserMayNotAdministrateThisWorkflowException:
        log.warning(f"User {user.username} is not allowed to call assign_user for task_id {reqdata.task_id}")
        raise HTTPException(status_code=403)


@router.post("/unassign_task", name="bff_admin_unassign_task")
def unassign_task(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: UnassignUserRequest,
) -> GetSingleTaskResponse:

    try:
        service_application.admin_unassign_task_without_checks(db=db, admin_user_id=user.id, task_id=reqdata.task_id)
        task = views.admin_get_single_task(db=db, task_id=reqdata.task_id)
        return GetSingleTaskResponse.model_validate(dict(task=task))
    except UserMayNotAdministrateThisWorkflowException:
        log.warning(f"User {user.username} is not allowed to call unassign_task for task_id {reqdata.task_id}")
        raise HTTPException(status_code=403)


# cancel workflow


@router.post("/cancel_workflow_instance", name="bff_admin_cancel_workflow_instance")
def cancel_workflow_instance(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: CancelWorkflowInstanceRequest,
) -> CancelWorkflowInstanceResponse:
    """Cancels a running instance.

    An instance that is already completed or cancelled is answered with 409
    ``workflow_instance_already_finished`` instead of being silently
    "cancelled" a second time.
    """

    try:
        service_application.admin_cancel_workflow(
            db=db,
            user_id=user.id,
            workflow_instance_id=reqdata.workflow_instance_id,
            reason=reqdata.reason,
        )
        return CancelWorkflowInstanceResponse()

    except UserMayNotAdministrateThisWorkflowException:
        log.warning(f"User {user.username} is not allowed to call cancel_workflow_instance for workflow_instance_id {reqdata.workflow_instance_id}")
        raise HTTPException(status_code=403)
    except WorkflowInstanceAlreadyFinishedException as error:
        return _conflict(
            "workflow_instance_already_finished",
            "This workflow is already finished and cannot be cancelled.",
            workflow_instance_id=str(error.workflow_instance_id),
        )
    except WorkflowInstanceBusyException as error:
        return _conflict(
            "workflow_instance_busy",
            "Another request is still working on this workflow instance.",
            workflow_instance_id=str(error.workflow_instance_id),
        )


# delete workflow


@router.post("/delete_workflow_instance", name="bff_admin_delete_workflow_instance")
def delete_workflow_instance(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: DeleteWorkflowInstanceRequest,
) -> DeleteWorkflowInstanceResponse:

    try:
        service_application.admin_delete_workflow(
            db=db,
            user_id=user.id,
            workflow_instance_id=reqdata.workflow_instance_id,
        )
        return DeleteWorkflowInstanceResponse()

    except UserMayNotAdministrateThisWorkflowException:
        log.warning(f"User {user.username} is not allowed to call delete_workflow_instance for workflow_instance_id {reqdata.workflow_instance_id}")
        raise HTTPException(status_code=403)
    except WorkflowInstanceBusyException as error:
        return _conflict(
            "workflow_instance_busy",
            "Another request is still working on this workflow instance.",
            workflow_instance_id=str(error.workflow_instance_id),
        )


@router.get("/system_information", name="bff_admin_system_information")
def get_system_information() -> GetSystemInformationResponse:

    resp = GetSystemInformationResponse()
    resp.build_number = os.environ.get("CI_COMMIT_SHA", "dev")

    return resp


@router.get("/get_task_states_per_workflow", name="bff_admin_get_task_states_per_workflow")
def get_task_states_per_workflow(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    wf_name: str,
) -> WorkflowStateResponse:
    result = service_application.admin_get_task_states_per_workflow(db=db, wf_name=wf_name, admin_user_id=user.id)
    return result


@router.get("/number_ranges", name="bff_admin_get_number_ranges")
def get_number_ranges(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> GetNumberRangesResponse:
    summaries = service_application.bff_admin_get_number_ranges(db=db, user_id=user.id)
    return GetNumberRangesResponse(ranges=[NumberRangeSummaryResponse.model_validate(s) for s in summaries])


@router.post("/number_range_allocations", name="bff_admin_get_number_range_allocations")
def get_number_range_allocations(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    range_name: str,
    bff_table_request_params: Annotated[
        bff_table.BffTableQuerySchemaBase,
        Depends(NumberRangeAllocationsBffTableQuerySchema),
    ],  # type: ignore
) -> GetNumberRangeAllocationsResponse:
    try:
        page = service_application.bff_admin_get_number_range_allocations(
            db=db,
            user_id=user.id,
            range_name=range_name,
            read_page=tables.offset_page(bff_table_request_params),
        )
    except DataModelNotFoundError:
        raise HTTPException(status_code=404)
    except DataModelForbiddenError:
        log.warning(f"User {user.username} is not allowed to view number range {range_name}")
        raise HTTPException(status_code=403)
    return GetNumberRangeAllocationsResponse(ITEMS=page.items, COUNT=page.count)


def _projection_errors():
    try:
        yield
    except UserMayNotAdministrateThisWorkflowException:
        raise http.HTTPException(status_code=403, detail="Forbidden")
    except ProjectionNotFoundError as error:
        raise http.HTTPException(status_code=404, detail=f"Projection '{error.name}' not found")


projections_router = APIRouter(
    tags=["wfe-bff-admin"],
    # Version check first: a stale tab whose session also expired must see the
    # version error, not a 401 that sends it into a login redirect (ADR 011).
    dependencies=[Depends(require_matching_client_version), Depends(require_realm_role("wf-user")), Depends(_projection_errors)],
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


@projections_router.get("/projections", name="data_bff_admin_get_projections")
def get_projections(db: Annotated[Session, Depends(get_db)], user_id: Annotated[uuid.UUID, Depends(get_user_id)]) -> GetProjectionsResponse:
    """Every projection with its revision, the progress of its rebuild, and what is waiting or failed."""
    return GetProjectionsResponse(projections=[ProjectionStatusResponse.model_validate(status) for status in service_application.admin_list_projections(db, user_id)])


@projections_router.post("/projection_failures", name="data_bff_admin_get_projection_failures")
def get_projection_failures(
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    projection: str,
    bff_table_request_params: Annotated[bff_table.BffTableQuerySchemaBase, Depends(ProjectionFailuresQuerySchema)],  # type: ignore
) -> GetProjectionFailuresResponse:
    """The workflow instances for which the projection gave up, with the error of the last attempt."""
    query = service_application.admin_projection_failures(db, user_id, projection)
    read_page = tables.offset_page(bff_table_request_params)
    page = read_page(db, query, order_by=DataProjectionState.last_attempt_at.desc())
    return GetProjectionFailuresResponse(ITEMS=page.items, COUNT=page.count)


@projections_router.post("/projection_runs", name="data_bff_admin_get_projection_runs")
def get_projection_runs(
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    projection: str,
    bff_table_request_params: Annotated[bff_table.BffTableQuerySchemaBase, Depends(ProjectionRunsQuerySchema)],  # type: ignore
) -> GetProjectionRunsResponse:
    """The finished attempts of the projection, as far as the history reaches."""
    query = service_application.admin_projection_runs(db, user_id, projection)
    read_page = tables.offset_page(bff_table_request_params)
    page = read_page(db, query, order_by=DataProjectionRun.id.desc())
    return GetProjectionRunsResponse(ITEMS=page.items, COUNT=page.count)


@projections_router.post("/retry_projection", name="data_bff_admin_retry_projection")
def retry_projection(db: Annotated[Session, Depends(get_db)], user_id: Annotated[uuid.UUID, Depends(get_user_id)], data: RetryProjectionRequest) -> RetryProjectionResponse:
    """Give the updates that failed their attempts back: of one workflow instance, or of all."""
    return RetryProjectionResponse(retried=service_application.admin_retry_projection(db, user_id, data.projection, data.workflow_instance_id))


@projections_router.post("/rebuild_projection", name="data_bff_admin_rebuild_projection")
def rebuild_projection(db: Annotated[Session, Depends(get_db)], user_id: Annotated[uuid.UUID, Depends(get_user_id)], data: RebuildProjectionRequest) -> RebuildProjectionResponse:
    """Have the rows of the projection built anew for every workflow instance."""
    return RebuildProjectionResponse(started=service_application.admin_rebuild_projection(db, user_id, data.projection))
