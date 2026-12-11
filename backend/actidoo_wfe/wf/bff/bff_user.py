# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import json
import logging
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Path, Query, Request, Response, status
from sqlalchemy.orm import Session

import actidoo_wfe.helpers.bff_table as bff_table
import actidoo_wfe.wf.service_form_templates as service_form_templates
import actidoo_wfe.wf.service_user as service_user
from actidoo_wfe import i18n as global_i18n
from actidoo_wfe.database import get_db
from actidoo_wfe.helpers.http import HTTPException, streaming_response_with_filecontent
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.bff import tables
from actidoo_wfe.wf.bff.bff_user_schema import (
    AssignTaskToMeRequest,
    AssignTaskToMeResponse,
    CancelWorkflowRequest,
    CancelWorkflowResponse,
    DeleteFormTemplateRequest,
    DeleteFormTemplateResponse,
    DeleteWorkflowRequest,
    DeleteWorkflowResponse,
    DownloadAttachmentRequest,
    FormTemplateListItem,
    GetMyWfeUserResponse,
    GetPinnedWorkflowsResponse,
    GetUserTasksResponse,
    GetUserTasksResponseUserTasks,
    GetWorkflowInstancesResponse,
    GetWorkflowInstancesWithTasksResponse,
    GetWorkflowsResponse,
    GetWorkflowsResponseItem,
    GetWorkflowStatisticsResponse,
    GetWorkflowStatisticsResponseItem,
    InlineUserResponse,
    ListFormTemplatesRequest,
    ListFormTemplatesResponse,
    LocaleItem,
    PreviewFormTemplateRequest,
    RefreshGetWorkflowSpecRequest,
    ResolveFormTemplateRequest,
    ResolveFormTemplateResponse,
    SaveFormTemplateRequest,
    SaveFormTemplateResponse,
    SaveUserSettingsRequest,
    SearchPropertyOptionsRequest,
    SearchPropertyOptionsResponse,
    SearchPropertyOptionsResponseItem,
    SkippedFieldItem,
    StartWorkflowRequest,
    StartWorkflowResponse,
    StartWorkflowWithDataRequest,
    StartWorkflowWithDataResponse,
    StripHiddenFieldsRequest,
    StripHiddenFieldsResponse,
    SubmitTaskDataErrorResponse,
    TogglePinnedWorkflowRequest,
    UserDelegationResponse,
    UserSettingsResponse,
    WorkflowSpecResponse,
)
from actidoo_wfe.wf.bff.deps import get_user, get_user_id, require_matching_client_version
from actidoo_wfe.wf.cross_context.imports import require_realm_role
from actidoo_wfe.wf.exceptions import (
    DataSourceNotFoundError,
    DataSourceParameterError,
    DataSourceRecordNotFoundError,
    FormTemplatesDisabledException,
    FormTemplatesNotAvailableException,
    InvalidWorkflowSpecException,
    PageNotFoundError,
    TaskNotAccessibleException,
    TemplateNotFoundException,
    UserMayNotCopyWorkflowException,
    UserMayNotStartWorkflowException,
    ValidationResultContainsErrors,
    WorkflowCopySourceNotFoundException,
)
from actidoo_wfe.wf.models import WorkflowUser
from actidoo_wfe.wf.types import (
    AggregateResponse,
    AreaResponse,
    Attachment,
    PageResponse,
    RecordsResponse,
    StartedWorkflowResponse,
    TaskFormResponse,
    UserTaskRepresentation,
    VersionChainResponse,
    WorkflowRepresentation,
)

log = logging.getLogger(__name__)

router = APIRouter(
    # Version check first: a stale tab whose session also expired must see the
    # version error, not a 401 that sends it into a login redirect (ADR 011).
    dependencies=[Depends(require_matching_client_version), Depends(require_realm_role("wf-user"))],
    tags=["wfe-bff-user"],
)


@router.post("/my_wfe_user", name="get_my_wfe_user")
def get_my_wfe_user(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> GetMyWfeUserResponse:
    wfe_user = service_application.get_user(db=db, user_id=user.id)
    workflows_the_user_is_admin_for = service_application.get_workflow_names_the_user_is_admin_for(db=db, user_id=user.id)
    return GetMyWfeUserResponse.model_validate(dict(**wfe_user.model_dump(), workflows_the_user_is_admin_for=workflows_the_user_is_admin_for))


@router.post("/start_workflow", name="start_workflow")
def start_workflow(
    reqdata: StartWorkflowRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> StartWorkflowResponse:
    try:
        workflow_id = service_application.start_workflow(
            db=db,
            name=reqdata.name,
            user_id=user.id,
            initial_task_data=reqdata.data,
            copy_from=reqdata.copy_from,
        )
    except WorkflowCopySourceNotFoundException:
        raise HTTPException(status_code=404, detail="Source workflow instance not found.")
    except UserMayNotCopyWorkflowException:
        raise HTTPException(status_code=403, detail="User may not copy this workflow instance.")
    except UserMayNotStartWorkflowException:
        log.warning(f"Starting workflow {reqdata.name} failed (not allowed)")
        raise HTTPException(
            status_code=403,
            detail=f"Starting workflow {reqdata.name} not allowed",
        )
    except Exception:
        log.exception(f"Starting workflow {reqdata.name} failed")
        raise HTTPException(
            status_code=500,
            detail=f"Starting workflow {reqdata.name} failed",
        )
    return StartWorkflowResponse(workflow_instance_id=workflow_id)


@router.post("/start_workflow_preview_with_data", name="start_workflow_preview_with_data")
def start_workflow_preview_with_data(
    reqdata: StartWorkflowWithDataRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> StartWorkflowWithDataResponse:
    try:
        preview = service_application.get_workflow_preview(
            db=db,
            name=reqdata.name,
            user_id=user.id,
            task_data=reqdata.data,
            copy_from=reqdata.copy_from,
        )
    except WorkflowCopySourceNotFoundException:
        raise HTTPException(status_code=404, detail="Source workflow instance not found.")
    except UserMayNotCopyWorkflowException:
        raise HTTPException(status_code=403, detail="User may not copy this workflow instance.")
    except UserMayNotStartWorkflowException:
        log.warning(f"Previewing workflow {reqdata.name} failed (not allowed)")
        raise HTTPException(
            status_code=403,
            detail=f"Previewing workflow {reqdata.name} not allowed",
        )
    except InvalidWorkflowSpecException:
        raise HTTPException(
            status_code=404,
            detail=f"Workflow spec {reqdata.name} not found",
        )
    except ValidationResultContainsErrors as ex:
        raise HTTPException(status_code=400, detail=ex.error_schema)
    except Exception:
        log.exception(f"Previewing workflow {reqdata.name} failed")
        raise HTTPException(
            status_code=500,
            detail=f"Previewing workflow {reqdata.name} failed",
        )

    return StartWorkflowWithDataResponse.model_validate(preview.model_dump())


@router.get("/my_usertasks/{state}", name="get_usertasks")
def get_my_usertasks(
    workflow_instance_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    state: Annotated[Literal["ready", "completed"], Path()],
) -> GetUserTasksResponse:
    tasks: list[UserTaskRepresentation] = service_application.get_usertasks_for_user_id(
        db=db,
        user_id=user.id,
        workflow_instance_id=workflow_instance_id,
        state=state,
    )

    return GetUserTasksResponse(
        usertasks=[GetUserTasksResponseUserTasks.model_validate(t) for t in tasks],
        workflow_instance=service_application.get_visible_workflow_instance(
            db=db,
            user_id=user.id,
            workflow_instance_id=workflow_instance_id,
        ),
    )


@router.post("/submit_task_data", name="submit_task_data")
def submit_task_data(
    task_id: uuid.UUID,
    task_data: dict,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    response: Response,
    delegate_comment: str | None = None,
) -> GetUserTasksResponse | SubmitTaskDataErrorResponse:
    try:
        success, workflow_instance_id = service_application.submit_task_data(
            db=db,
            user_id=user.id,
            task_id=task_id,
            task_data=task_data,
            delegate_comment=delegate_comment,
        )

        tasks: list[UserTaskRepresentation] = service_application.get_usertasks_for_user_id(
            db=db,
            user_id=user.id,
            workflow_instance_id=workflow_instance_id,
            state="ready",
        )

        return GetUserTasksResponse(
            usertasks=[GetUserTasksResponseUserTasks.model_validate(t) for t in tasks],
            # Same shape as get_my_usertasks: the task page must not lose the
            # instance title when this response replaces its store data.
            workflow_instance=service_application.get_visible_workflow_instance(
                db=db,
                user_id=user.id,
                workflow_instance_id=workflow_instance_id,
            ),
        )
    except ValidationResultContainsErrors as ex:
        response.status_code = status.HTTP_400_BAD_REQUEST
        return SubmitTaskDataErrorResponse(
            error_schema=ex.error_schema,
        )


@router.post("/form_templates/list", name="list_form_templates")
def list_form_templates(
    reqdata: ListFormTemplatesRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> ListFormTemplatesResponse:
    try:
        rows, template_mode = service_form_templates.list_templates(
            db=db,
            user_id=user.id,
            task_id=reqdata.task_id,
        )
    except FormTemplatesNotAvailableException:
        # Task has no form -> nothing to list; report as disabled so the UI hides the actions.
        return ListFormTemplatesResponse(templates=[], template_mode="off")
    except TaskNotAccessibleException:
        raise HTTPException(status_code=404, detail="Task not found")

    return ListFormTemplatesResponse(
        templates=[
            FormTemplateListItem(id=row.id, name=row.template_name, created_at=row.created_at, updated_at=row.updated_at)
            for row in rows
        ],
        template_mode=template_mode,
    )


@router.post("/form_templates/save", name="save_form_template")
def save_form_template(
    reqdata: SaveFormTemplateRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> SaveFormTemplateResponse:
    try:
        row = service_form_templates.save_template(
            db=db,
            user_id=user.id,
            task_id=reqdata.task_id,
            template_name=reqdata.template_name,
            template_data=reqdata.template_data,
        )
    except FormTemplatesDisabledException:
        raise HTTPException(status_code=409, detail="Form templates are disabled for this form")
    except FormTemplatesNotAvailableException:
        raise HTTPException(status_code=409, detail="This task has no form")
    except TaskNotAccessibleException:
        raise HTTPException(status_code=404, detail="Task not found")
    except ValueError as ex:
        raise HTTPException(status_code=400, detail=str(ex))

    return SaveFormTemplateResponse(id=row.id, name=row.template_name, created_at=row.created_at, updated_at=row.updated_at)


@router.post("/form_templates/preview", name="preview_form_template")
def preview_form_template(
    reqdata: PreviewFormTemplateRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> ResolveFormTemplateResponse:
    try:
        result = service_form_templates.preview_template(
            db=db,
            user_id=user.id,
            task_id=reqdata.task_id,
            template_data=reqdata.template_data,
        )
    except FormTemplatesDisabledException:
        raise HTTPException(status_code=409, detail="Form templates are disabled for this form")
    except FormTemplatesNotAvailableException:
        raise HTTPException(status_code=409, detail="This task has no form")
    except TaskNotAccessibleException:
        raise HTTPException(status_code=404, detail="Task not found")

    return ResolveFormTemplateResponse(
        applicable_data=result.applicable_data,
        skipped_fields=[SkippedFieldItem(key=item["key"], label=item["label"], value=item.get("value")) for item in result.skipped_fields],
    )


@router.post("/form_templates/resolve", name="resolve_form_template")
def resolve_form_template(
    reqdata: ResolveFormTemplateRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> ResolveFormTemplateResponse:
    try:
        result = service_form_templates.resolve_template_for_apply(
            db=db,
            user_id=user.id,
            task_id=reqdata.task_id,
            template_id=reqdata.template_id,
        )
    except TemplateNotFoundException:
        raise HTTPException(status_code=404, detail="Template not found")
    except FormTemplatesDisabledException:
        raise HTTPException(status_code=409, detail="Form templates are disabled for this form")
    except FormTemplatesNotAvailableException:
        raise HTTPException(status_code=409, detail="This task has no form")
    except TaskNotAccessibleException:
        raise HTTPException(status_code=404, detail="Task not found")

    return ResolveFormTemplateResponse(
        applicable_data=result.applicable_data,
        skipped_fields=[SkippedFieldItem(key=item["key"], label=item["label"], value=item.get("value")) for item in result.skipped_fields],
    )


@router.post("/form_templates/delete", name="delete_form_template")
def delete_form_template(
    reqdata: DeleteFormTemplateRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> DeleteFormTemplateResponse:
    try:
        service_form_templates.delete_template(db=db, user_id=user.id, template_id=reqdata.template_id)
    except TemplateNotFoundException:
        raise HTTPException(status_code=404, detail="Template not found")

    return DeleteFormTemplateResponse()


_WORKFLOW_INSTANCE_FILTER_FIELDS = [
    bff_table.UUidSearchFilterField(name="id"),
    bff_table.TextSearchFilterField(name="name"),
    bff_table.TextSearchFilterField(name="title"),
    bff_table.TextSearchFilterField(name="subtitle"),
    bff_table.DatetimeSearchFilterField(name="created_at"),
    bff_table.DatetimeSearchFilterField(name="completed_at"),
    bff_table.BooleanFilterField(name="is_completed"),
]

WorkflowInstancesBffTableQuerySchema = bff_table.get_bff_table_query_schema(
    schema_name="WorkflowInstancesBffTableQuerySchema",
    sorting_fields=["id", "name", "title", "subtitle", "created_at", "completed_at", "is_completed"],
    filter_fields=_WORKFLOW_INSTANCE_FILTER_FIELDS,
    add_global_search_filter=True,
)

# The cursor route advertises only what it honors: limit + cursor + search.
# The filter fields feed the global-search clause; per-field filters and column
# sorting stay exclusive to the offset-paginated route above.
WorkflowInstancesCursorQuerySchema = bff_table.get_cursor_bff_table_query_schema(
    schema_name="WorkflowInstancesCursorQuerySchema",
    filter_fields=_WORKFLOW_INSTANCE_FILTER_FIELDS,
    add_global_search_filter=True,
)


@router.post(
    "/my_initiated_workflow_instances",
    name="get_my_initiated_workflow_instances",
)
def get_my_initiated_workflow_instances(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    bff_table_request_params: Annotated[
        bff_table.BffTableQuerySchemaBase,
        Depends(WorkflowInstancesBffTableQuerySchema),
    ],  # type: ignore
) -> GetWorkflowInstancesResponse:
    ppp = WorkflowInstancesBffTableQuerySchema.parse_obj(bff_table_request_params)

    workflows: GetWorkflowInstancesResponse = GetWorkflowInstancesResponse.model_validate(
        service_application.bff_user_get_initiated_workflows(
            db=db,
            read_page=tables.offset_page(ppp),
            user_id=user.id,
        ),
    )

    return workflows


@router.post(
    "/workflow_instances_with_tasks/{state}",
    name="get_workflow_instances_with_tasks",
)
def get_workflow_instances_with_tasks(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    bff_table_request_params: Annotated[
        bff_table.BffTableQuerySchemaBase,
        Depends(WorkflowInstancesCursorQuerySchema),
    ],  # type: ignore
    state: Annotated[Literal["ready", "completed"], Path()],
    # Narrows the list to the named workflows. May be given several times.
    workflow_names: Annotated[list[str] | None, Query(alias="workflow_name")] = None,
) -> GetWorkflowInstancesWithTasksResponse:
    ppp = WorkflowInstancesCursorQuerySchema.parse_obj(bff_table_request_params)

    workflows: GetWorkflowInstancesWithTasksResponse = GetWorkflowInstancesWithTasksResponse.model_validate(
        service_application.bff_get_workflows_with_usertasks(
            db=db,
            read_page=tables.cursor_page(ppp),
            user_id=user.id,
            state=state,
            workflow_names=set(workflow_names) if workflow_names is not None else None,
        ),
    )

    return workflows


@router.get("/workflows", name="get_workflows")
def get_workflows(db: Annotated[Session, Depends(get_db)], user: Annotated[WorkflowUser, Depends(get_user)]):

    workflows: list[WorkflowRepresentation] = service_application.get_allowed_workflows_to_start(db=db, user_id=user.id)

    return GetWorkflowsResponse(
        workflows=[GetWorkflowsResponseItem(name=x.name, title=x.title) for x in workflows],
    )


@router.get("/pinned_workflows", name="get_pinned_workflows")
def get_pinned_workflows(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> GetPinnedWorkflowsResponse:
    return GetPinnedWorkflowsResponse(
        pinned_workflow_names=service_user.get_pinned_workflow_names(db=db, user_id=user.id),
    )


@router.post("/toggle_pinned_workflow", name="toggle_pinned_workflow")
def toggle_pinned_workflow(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: TogglePinnedWorkflowRequest,
) -> GetPinnedWorkflowsResponse:
    return GetPinnedWorkflowsResponse(
        pinned_workflow_names=service_user.toggle_pinned_workflow(db=db, user_id=user.id, name=reqdata.name),
    )


@router.post("/assign_task_to_me", name="assign_task")
def assign_task_to_me(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: AssignTaskToMeRequest,
) -> AssignTaskToMeResponse:
    service_application.assign_task_to_me(
        db=db,
        user_id=user.id,
        task_id=reqdata.task_id,
    )

    return AssignTaskToMeResponse()


@router.post("/unassign_task_from_me", name="unassign_task")
def unassign_task_from_me(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: AssignTaskToMeRequest,
) -> AssignTaskToMeResponse:
    service_application.unassign_task_from_me(
        db=db,
        user_id=user.id,
        task_id=reqdata.task_id,
    )

    return AssignTaskToMeResponse()


@router.post("/search_property_options", name="get_property_options")
def search_property_options(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    search_options: SearchPropertyOptionsRequest,
) -> SearchPropertyOptionsResponse:
    page = service_application.search_property_options(
        db=db,
        user_id=user.id,
        task_id=search_options.task_id,
        property_path=search_options.property_path,
        search=search_options.search,
        include_value=search_options.include_value,
        form_data=search_options.form_data,
        offset=search_options.offset,
    )

    return SearchPropertyOptionsResponse(
        options=[SearchPropertyOptionsResponseItem(value=option[0], label=option[1]) for option in page.options],
        has_more=page.has_more,
        next_offset=page.next_offset,
    )


@router.post("/strip_hidden_fields", name="strip_hidden_fields")
def strip_hidden_fields(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: StripHiddenFieldsRequest,
) -> StripHiddenFieldsResponse:
    form_data = service_application.strip_hidden_form_fields(
        db=db,
        user_id=user.id,
        task_id=reqdata.task_id,
        form_data=reqdata.form_data,
    )
    return StripHiddenFieldsResponse(form_data=form_data)


@router.post("/download_attachment", name="download_attachment")
def download_attachment(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    search_options: DownloadAttachmentRequest,
) -> Response:
    attachment: Attachment = service_application.verify_assigned_user_and_download_attachment(
        db=db,
        user_id=user.id,
        task_id=search_options.task_id,
        hash=search_options.hash,
    )

    return streaming_response_with_filecontent(
        binary=attachment.data,
        filename=attachment.filename,
        mimetype=attachment.mimetype,
    )


@router.post("/refresh_get_workflow_spec", name="refresh_get_workflow_spec")
def refresh_get_workflow_spec(
    db: Annotated[Session, Depends(get_db)],
    req_data: RefreshGetWorkflowSpecRequest,
) -> WorkflowSpecResponse:
    spec = service_application.refresh_get_workflow_spec(db=db, name=req_data.name, file_type="bpmn", version=None)

    return WorkflowSpecResponse.model_validate(spec)


@router.post("/cancel_workflow", name="cancel_workflow")
def cancel_workflow(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: CancelWorkflowRequest,
) -> CancelWorkflowResponse:
    service_application.user_cancel_workflow(
        db=db,
        user_id=user.id,
        task_id=reqdata.task_id,
        reason=reqdata.reason,
    )

    return CancelWorkflowResponse()


@router.post("/delete_workflow", name="delete_workflow")
def delete_workflow(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: DeleteWorkflowRequest,
) -> DeleteWorkflowResponse:
    service_application.user_delete_workflow(
        db=db,
        user_id=user.id,
        task_id=reqdata.task_id,
    )

    return DeleteWorkflowResponse()


@router.get("/statistics", name="get_workflow_statistics")
def get_workflow_statistics(db: Annotated[Session, Depends(get_db)], user: Annotated[WorkflowUser, Depends(get_user)]):

    workflows = service_application.get_workflow_statistics(db=db, user_id=user.id)

    return GetWorkflowStatisticsResponse(
        workflows=[GetWorkflowStatisticsResponseItem.model_validate(x) for x in workflows],
    )


def _serialize_user_delegations(db: Session, user_id: uuid.UUID) -> list[UserDelegationResponse]:
    delegations = service_user.list_user_delegations(db=db, principal_user_id=user_id)
    responses: list[UserDelegationResponse] = []
    for delegation in delegations:
        delegate = delegation.delegate
        responses.append(
            UserDelegationResponse(
                delegate_user_id=delegation.delegate_user_id,
                valid_until=delegation.valid_until,
                delegate=InlineUserResponse(
                    id=delegate.id,
                    full_name=delegate.full_name,
                    username=delegate.username,
                    email=delegate.email,
                ),
            ),
        )
    return responses


@router.post("/user_settings", name="save_user_settings")
def save_user_settings(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
    reqdata: SaveUserSettingsRequest,
) -> UserSettingsResponse:

    delegations = [(d.delegate_user_id, d.valid_until) for d in reqdata.delegations] if reqdata.delegations is not None else None

    updated_user = service_user.update_user_settings(
        db=db,
        user_id=user.id,
        locale=reqdata.locale,
        delegations=delegations,
        receive_error_task_reminder=reqdata.receive_error_task_reminder,
    )

    locales = global_i18n.get_supported_locales()
    delegation_responses = _serialize_user_delegations(db=db, user_id=user.id)

    return UserSettingsResponse(
        locale=updated_user.locale,
        supported_locales=[LocaleItem(**l) for l in locales],
        delegations=delegation_responses,
        receive_error_task_reminder=updated_user.receive_error_task_reminder,
    )


@router.get("/user_settings", name="get_user_settings")
def get_user_settings(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[WorkflowUser, Depends(get_user)],
) -> UserSettingsResponse:
    user = service_user.get_user_settings(
        db=db,
        user_id=user.id,
    )

    locales = global_i18n.get_supported_locales()
    delegation_responses = _serialize_user_delegations(db=db, user_id=user.id)

    return UserSettingsResponse(
        locale=user.locale,
        supported_locales=[LocaleItem(**l) for l in locales],
        delegations=delegation_responses,
        receive_error_task_reminder=user.receive_error_task_reminder,
    )


def _page_errors():
    """Turns what the service raises into HTTP answers.

    A page or source that does not exist and one the user may not use give the
    same answer, so the answer tells nothing about what exists.
    """
    try:
        yield
    except (PageNotFoundError, DataSourceNotFoundError, DataSourceRecordNotFoundError):
        raise HTTPException(status_code=404, detail="Not found")
    except DataSourceParameterError as error:
        raise HTTPException(status_code=422, detail=error.errors)
    except UserMayNotStartWorkflowException:
        raise HTTPException(status_code=403, detail="Starting the workflow is not allowed")


def _source_params(params: str = "{}") -> dict:
    """The parameters of a data source, sent as one JSON object in ``params``."""
    try:
        source_params = json.loads(params)
    except ValueError:
        source_params = None
    if not isinstance(source_params, dict):
        raise HTTPException(status_code=422, detail="params must be a JSON object")
    return source_params


# The browser opens these by navigation (a link, a new tab), which cannot carry
# the version header. They only read, and the bundle never parses what they
# return, so they stay outside the version check (ADR 011).
page_downloads_router = APIRouter(
    tags=["wfe-bff-user"],
    dependencies=[
        Depends(require_realm_role("wf-user")),
        Depends(_page_errors),
    ],
)

pages_router = APIRouter(
    tags=["wfe-bff-user"],
    # Version check first: a stale tab whose session also expired must see the
    # version error, not a 401 that sends it into a login redirect (ADR 011).
    dependencies=[
        Depends(require_matching_client_version),
        Depends(require_realm_role("wf-user")),
        Depends(_page_errors),
    ],
)


@pages_router.get("/areas", name="pages_list_areas")
def list_areas(
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
) -> list[AreaResponse]:
    """The areas of the menu with the entries the current user may use."""
    return service_application.list_areas(db=db, user_id=user_id)


@pages_router.get("/pages/{page_name}", name="pages_render_page")
def render_page(
    page_name: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
) -> PageResponse:
    """The page for the current user. The query parameters carry the values of its inputs and selections."""
    return service_application.render_page(db=db, user_id=user_id, page_name=page_name, values=request.query_params)


@pages_router.get("/pages/{page_name}/sources/{source_name}/records", name="pages_list_records")
def list_records(
    page_name: str,
    source_name: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    source_params: Annotated[dict, Depends(_source_params)],
) -> RecordsResponse:
    """Records of a data source that the page declares.

    ``params`` holds the parameters of the source as a JSON object. The other
    query parameters page, sort, search and filter the records.
    """
    with service_application.page_records(db=db, user_id=user_id, page_name=page_name, source_name=source_name, params=source_params) as source:
        return tables.record_page(db, source, request.query_params)


@page_downloads_router.get("/pages/{page_name}/sources/{source_name}/export.csv", name="pages_export_records")
def export_records(
    page_name: str,
    source_name: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    source_params: Annotated[dict, Depends(_source_params)],
) -> Response:
    """The records of a data source that the page declares, as CSV.

    The parameters are those of the records route. The export follows the
    search, the filters and the order, and holds every record that matches.
    """
    with service_application.page_records(db=db, user_id=user_id, page_name=page_name, source_name=source_name, params=source_params) as source:
        content, filename = source.csv(db, tables.source_table(db, source, request.query_params).get_all_data())
    # utf-8-sig: with the byte order mark, Excel reads the file as UTF-8.
    return streaming_response_with_filecontent(binary=content.encode("utf-8-sig"), filename=filename, mimetype="text/csv")


@pages_router.get("/pages/{page_name}/sources/{source_name}/aggregate", name="pages_get_aggregate")
def get_aggregate(
    page_name: str,
    source_name: str,
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    source_params: Annotated[dict, Depends(_source_params)],
    measure: str = "count",
    field: str | None = None,
    group_by: str | None = None,
    bucket: str | None = None,
) -> AggregateResponse:
    """A count, sum or average over the records of a data source that the page declares.

    ``params`` holds the parameters of the source as a JSON object. ``measure``
    is ``count``, ``sum`` or ``avg``, the last two of ``field``. ``group_by``
    names the field to group by, ``bucket`` the time bucket for it: ``day``,
    ``week``, ``month`` or ``year``.
    """
    return service_application.get_page_aggregate(db=db, user_id=user_id, page_name=page_name, source_name=source_name, params=source_params, measure=measure, field=field, group_by=group_by, bucket=bucket)


@pages_router.get("/pages/{page_name}/sources/{source_name}/records/{key}/versions", name="pages_record_versions")
def record_versions(
    page_name: str,
    source_name: str,
    key: str,
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    source_params: Annotated[dict, Depends(_source_params)],
) -> VersionChainResponse:
    """The versions of a record of a data model, oldest first.

    The source must deliver the record to the user with ``params``.
    """
    return service_application.get_page_record_versions(db=db, user_id=user_id, page_name=page_name, source_name=source_name, params=source_params, key=key)


@page_downloads_router.get("/pages/{page_name}/sources/{source_name}/records/{key}/versions/{version}/attachments/{file_hash}", name="pages_download_record_attachment")
def download_record_attachment(
    page_name: str,
    source_name: str,
    key: str,
    version: int,
    file_hash: str,
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    source_params: Annotated[dict, Depends(_source_params)],
) -> Response:
    """A file that one version of such a record holds."""
    file = service_application.get_page_record_file(db=db, user_id=user_id, page_name=page_name, source_name=source_name, params=source_params, key=key, version=version, file_hash=file_hash)
    return streaming_response_with_filecontent(binary=file.data, filename=file.filename, mimetype=file.mimetype)


@pages_router.post("/pages/{page_name}/sources/{source_name}/actions/{action}", name="pages_start_record_action")
def start_record_action(
    page_name: str,
    source_name: str,
    key: Annotated[str, Body(embed=True)],
    action: str,
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    source_params: Annotated[dict, Depends(_source_params)],
) -> StartedWorkflowResponse:
    """Start the follow-up workflow that a record offers.

    The client names the record and the action only. What the workflow starts
    with is built from the record on the server.
    """
    workflow_instance_id = service_application.start_page_record_action(db=db, user_id=user_id, page_name=page_name, source_name=source_name, params=source_params, key=key, action=action)
    return StartedWorkflowResponse(workflow_instance_id=str(workflow_instance_id))


@pages_router.get("/pages/{page_name}/sources/{source_name}/instances/{instance_id}/tasks/{task_id}/form", name="pages_get_task_form")
def get_task_form(
    page_name: str,
    source_name: str,
    instance_id: uuid.UUID,
    task_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    source_params: Annotated[dict, Depends(_source_params)],
) -> TaskFormResponse:
    """The read-only form of a completed user task.

    The source must grant access to task data and deliver the workflow instance
    to the user with ``params``.
    """
    return service_application.get_page_task_form(db=db, user_id=user_id, page_name=page_name, source_name=source_name, params=source_params, instance_id=instance_id, task_id=task_id)


@page_downloads_router.get("/pages/{page_name}/sources/{source_name}/instances/{instance_id}/tasks/{task_id}/attachments/{file_hash}", name="pages_download_task_attachment")
def download_task_attachment(
    page_name: str,
    source_name: str,
    instance_id: uuid.UUID,
    task_id: uuid.UUID,
    file_hash: str,
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
    source_params: Annotated[dict, Depends(_source_params)],
) -> Response:
    """A file that the read-only form of a completed user task shows."""
    file = service_application.get_page_task_form_file(db=db, user_id=user_id, page_name=page_name, source_name=source_name, params=source_params, instance_id=instance_id, task_id=task_id, file_hash=file_hash)
    return streaming_response_with_filecontent(binary=file.data, filename=file.filename, mimetype=file.mimetype)
