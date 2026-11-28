# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import datetime
import uuid
from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from actidoo_wfe.helpers.schema import PaginatedDataSchema


class InlineUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str | None = Field(default_factory=lambda: None)
    username: str | None = Field(default_factory=lambda: None)
    email: str | None = Field(default_factory=lambda: None)


class InlineUserAdminResponse(InlineUserResponse):
    first_name: str | None = Field(default_factory=lambda: None)
    last_name: str | None = Field(default_factory=lambda: None)
    is_service_user: bool | None = Field(default_factory=lambda: None)
    created_at: datetime.datetime | None = Field(default=None)
    roles: list[str] = Field(default_factory=list)


class WorkflowDeadlineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    urgency_at: datetime.datetime | None = None
    critical_at: datetime.datetime | None = None
    level: str = "normal"


class InlineWorkflowInstance(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    title: str
    subtitle: str | None
    is_completed: bool
    created_at: datetime.datetime
    completed_at: datetime.datetime | None
    created_by: InlineUserResponse
    is_readonly: bool = Field(default=False)


class GetAllTasksResponseItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    title: str
    id: uuid.UUID
    lane: str | None
    lane_roles: list[str] | None
    lane_initiator: bool
    jsonschema: dict | None
    uischema: dict | None
    assigned_user: Optional["InlineUserResponse"]
    assigned_delegate_user: Optional["InlineUserResponse"]
    triggered_by: Optional["InlineUserResponse"]
    completed_by_user: Optional["InlineUserResponse"]
    completed_by_delegate_user: Optional["InlineUserResponse"]
    delegate_submit_comment: str | None = Field(default=None)
    can_be_unassigned: bool
    data: dict | list | None
    state_ready: bool
    state_completed: bool
    state_error: bool
    state_cancelled: bool
    created_at: datetime.datetime
    completed_at: datetime.datetime | None
    workflow_instance: InlineWorkflowInstance
    error_stacktrace: str | None
    is_readonly: bool = Field(default=False)
    deadline: WorkflowDeadlineResponse | None = None


GetAllTasksResponse = PaginatedDataSchema[GetAllTasksResponseItem]


class GetSingleTaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    task: GetAllTasksResponseItem


class GetAllWorkflowInstancesResponseItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    title: str
    subtitle: str | None = Field(default_factory=lambda: None)
    is_completed: bool
    has_task_in_error_state: bool
    created_by: InlineUserResponse
    created_at: datetime.datetime
    completed_at: datetime.datetime | None = Field(default=None)
    cancelled_by: InlineUserResponse | None = None
    cancel_reason: str | None = None
    deadline: WorkflowDeadlineResponse | None = None


GetAllWorkflowInstancesResponse = PaginatedDataSchema[GetAllWorkflowInstancesResponseItem]


class ReplaceTaskDataRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    task_id: uuid.UUID
    data: dict


# class ReplaceTaskDataResponse(BaseModel):
#    model_config = ConfigDict(from_attributes=True)


class ExecuteErroneousTaskRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    task_id: uuid.UUID


class DownloadAttachmentRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    task_id: uuid.UUID
    hash: str


class SearchUsersRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    search: str = Field(default_factory=lambda: "")
    include_value: str | None = Field(default_factory=lambda: None)


class SearchUsersResponseItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    value: uuid.UUID
    label: str


class SearchUsersResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    options: list["SearchUsersResponseItem"]


class AssignUserRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    task_id: uuid.UUID
    user_id: uuid.UUID


# class AssignUserResponse(BaseModel):
#    model_config = ConfigDict(from_attributes=True)


class UnassignUserRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    task_id: uuid.UUID


# class UnassignUserResponse(BaseModel):
#    model_config = ConfigDict(from_attributes=True)


class CancelWorkflowInstanceRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    workflow_instance_id: uuid.UUID
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class CancelWorkflowInstanceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class DeleteWorkflowInstanceRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    workflow_instance_id: uuid.UUID


class DeleteWorkflowInstanceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class GetSystemInformationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    build_number: str = Field(default_factory=lambda: "dev")


class GetAllUsersResponseItem(InlineUserAdminResponse):
    pass


GetAllUsersResponse = PaginatedDataSchema[GetAllUsersResponseItem]


class GetUserDetailRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID


class DelegationInput(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    delegate_user_id: uuid.UUID
    valid_until: datetime.datetime | None


class SetUserDelegationsRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    delegations: list["DelegationInput"] = Field(default_factory=list)


class UserDelegationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    delegate: InlineUserResponse
    valid_until: datetime.datetime | None


class GetUserDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user: InlineUserAdminResponse
    delegations: list["UserDelegationResponse"] = Field(default_factory=list)


# --- Number ranges (ADR 012): read-only administrative view ---------------


class NumberRangeScopeStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scope_key: str
    count: int
    highest_value: int
    last_formatted: str
    last_issued_at: datetime.datetime | None


class NumberRangeSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    table: str
    workflows: list[str]
    scopes: list[NumberRangeScopeStatusResponse]


class GetNumberRangesResponse(BaseModel):
    ranges: list[NumberRangeSummaryResponse]


class NumberRangeAllocationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    scope_key: str
    value: int
    formatted: str
    workflow_instance_id: uuid.UUID
    workflow_instance_task_id: uuid.UUID
    alloc_key: str
    created_at: datetime.datetime | None


class GetNumberRangeAllocationsResponse(PaginatedDataSchema[NumberRangeAllocationResponse]):
    pass


class ProjectionStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    workflow: str
    revision: int | None
    # rebuilding, updating or up_to_date
    status: str
    rebuild_started_at: datetime.datetime | None
    rebuild_finished_at: datetime.datetime | None
    rebuilt: int
    instances: int
    pending: int
    oldest_pending_since: datetime.datetime | None
    failed: int
    last_success_at: datetime.datetime | None


class GetProjectionsResponse(BaseModel):
    projections: list[ProjectionStatusResponse]


class ProjectionFailureResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    workflow_instance_id: uuid.UUID
    attempts: int
    last_attempt_at: datetime.datetime | None
    error: str | None
    pending_since: datetime.datetime | None
    requested_revision: int
    processed_revision: int | None
    processed_at: datetime.datetime | None


class GetProjectionFailuresResponse(PaginatedDataSchema[ProjectionFailureResponse]):
    pass


class ProjectionRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    workflow_instance_id: uuid.UUID
    # published or failed
    outcome: str
    workflow_revision: int
    projection_revision: int
    finished_at: datetime.datetime
    duration_ms: int
    row_count: int | None
    detail: str | None


class GetProjectionRunsResponse(PaginatedDataSchema[ProjectionRunResponse]):
    pass


class RetryProjectionRequest(BaseModel):
    projection: str
    # Without it: every workflow instance for which the projection gave up.
    workflow_instance_id: uuid.UUID | None = None


class RetryProjectionResponse(BaseModel):
    retried: int


class RebuildProjectionRequest(BaseModel):
    projection: str


class RebuildProjectionResponse(BaseModel):
    # False if a rebuild was under way already.
    started: bool
