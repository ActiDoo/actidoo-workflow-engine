# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Pages BFF: renders a page and serves what its blocks ask for."""

from __future__ import annotations

import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from actidoo_wfe.database import get_db
from actidoo_wfe.helpers.http import HTTPException, streaming_response_with_filecontent
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.bff.deps import get_user_id, require_matching_client_version
from actidoo_wfe.wf.cross_context.imports import require_realm_role
from actidoo_wfe.wf.exceptions import DataSourceNotFoundError, DataSourceParameterError, DataSourceRecordNotFoundError, PageNotFoundError, UserMayNotStartWorkflowException
from actidoo_wfe.wf.types_data_source import AggregateResponse, RecordsResponse, VersionChainResponse
from actidoo_wfe.wf.types_page import AreaResponse, PageResponse, StartedWorkflowResponse, TaskFormResponse


def _map_errors():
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
downloads = APIRouter(
    tags=["pages-bff-user"],
    dependencies=[
        Depends(require_realm_role("wf-user")),
        Depends(_map_errors),
    ],
)

router = APIRouter(
    tags=["pages-bff-user"],
    # Version check first: a stale tab whose session also expired must see the
    # version error, not a 401 that sends it into a login redirect (ADR 011).
    dependencies=[
        Depends(require_matching_client_version),
        Depends(require_realm_role("wf-user")),
        Depends(_map_errors),
    ],
)


@router.get("/areas", name="pages_list_areas")
def list_areas(
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
) -> list[AreaResponse]:
    """The areas of the menu with the entries the current user may use."""
    return service_application.list_areas(db=db, user_id=user_id)


@router.get("/pages/{page_name}", name="pages_render_page")
def render_page(
    page_name: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user_id: Annotated[uuid.UUID, Depends(get_user_id)],
) -> PageResponse:
    """The page for the current user. The query parameters carry the values of its inputs and selections."""
    return service_application.render_page(db=db, user_id=user_id, page_name=page_name, values=request.query_params)


@router.get("/pages/{page_name}/sources/{source_name}/records", name="pages_list_records")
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
    return service_application.list_page_records(db=db, user_id=user_id, page_name=page_name, source_name=source_name, params=source_params, query_params=request.query_params)


@downloads.get("/pages/{page_name}/sources/{source_name}/export.csv", name="pages_export_records")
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
    content, filename = service_application.export_page_records(db=db, user_id=user_id, page_name=page_name, source_name=source_name, params=source_params, query_params=request.query_params)
    # utf-8-sig: with the byte order mark, Excel reads the file as UTF-8.
    return streaming_response_with_filecontent(binary=content.encode("utf-8-sig"), filename=filename, mimetype="text/csv")


@router.get("/pages/{page_name}/sources/{source_name}/aggregate", name="pages_get_aggregate")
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


@router.get("/pages/{page_name}/sources/{source_name}/records/{key}/versions", name="pages_record_versions")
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


@downloads.get("/pages/{page_name}/sources/{source_name}/records/{key}/versions/{version}/attachments/{file_hash}", name="pages_download_record_attachment")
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


@router.post("/pages/{page_name}/sources/{source_name}/records/{key}/actions/{action}", name="pages_start_record_action")
def start_record_action(
    page_name: str,
    source_name: str,
    key: str,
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


@router.get("/pages/{page_name}/sources/{source_name}/instances/{instance_id}/tasks/{task_id}/form", name="pages_get_task_form")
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


@downloads.get("/pages/{page_name}/sources/{source_name}/instances/{instance_id}/tasks/{task_id}/attachments/{file_hash}", name="pages_download_task_attachment")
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
