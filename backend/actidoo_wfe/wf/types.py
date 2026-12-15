# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import dataclasses
import datetime
import uuid
from collections.abc import Callable, Iterable
from typing import Annotated, Any, Dict, List, Literal, NamedTuple, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_serializer
from SpiffWorkflow.task import Task

from actidoo_wfe.helpers.schema import PaginatedDataSchema
from actidoo_wfe.helpers.time import dt_now_aware
from actidoo_wfe.settings import settings


class UserRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    email: str | None
    first_name: str | None
    last_name: str | None
    roles: set[str]
    is_service_user: bool
    locale: str = Field(default=settings.default_locale)
    claims: dict[str, Any] = Field(default_factory=dict)

    def is_same(self, other: Optional["UserRepresentation"]) -> bool:
        return other is not None and other.id == self.id

    @computed_field
    @property
    def full_name(self) -> str:
        if self.first_name is not None and self.last_name is not None:
            return self.first_name + " " + self.last_name
        elif self.email:
            return self.email
        else:
            return self.username

    # For storing the user inside the workflow, we need to convert uuids to str when calling dict()
    @field_serializer("id")
    def serialize_id(self, id: uuid.UUID, _info):
        return str(id)

    @field_serializer("roles")
    def serialize_roles(self, roles: set[str], _info):
        return list(roles)


class InlineUserRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    first_name: str | None = Field(default_factory=lambda: None)
    last_name: str | None = Field(default_factory=lambda: None)
    email: str | None
    is_service_user: bool = Field(default_factory=lambda: False)

    @property
    def full_name(self):
        if self.first_name is not None and self.last_name is not None:
            return self.first_name + " " + self.last_name
        else:
            return self.email

class TaskDeadlineRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    urgency_at: datetime.datetime | None = Field(default=None)
    critical_at: datetime.datetime | None = Field(default=None)
    level: Literal["normal", "urgency", "critical"] = Field(default="normal")

    @staticmethod
    def highest(deadlines: list["TaskDeadlineRepresentation | None"]) -> "TaskDeadlineRepresentation | None":
        """The deadline that matters most in a list of task deadlines: the highest
        level, and among equals the one reached first."""
        candidates = [deadline for deadline in deadlines if deadline is not None]
        if not candidates:
            return None

        level_priority = {"normal": 0, "urgency": 1, "critical": 2}

        def _reference_timestamp(deadline: TaskDeadlineRepresentation) -> float:
            if deadline.level == "critical" and deadline.critical_at is not None:
                return deadline.critical_at.timestamp()
            if deadline.urgency_at is not None:
                return deadline.urgency_at.timestamp()
            if deadline.critical_at is not None:
                return deadline.critical_at.timestamp()
            return float("inf")

        return max(
            candidates,
            key=lambda deadline: (level_priority.get(deadline.level, 0), -_reference_timestamp(deadline)),
        )


    @classmethod
    def from_timestamps(
        cls,
        urgency_at: datetime.datetime | None,
        critical_at: datetime.datetime | None,
        now: datetime.datetime | None = None,
    ) -> "TaskDeadlineRepresentation | None":
        """Deadline representation of a task row: its stored timestamps plus the
        level they have reached at ``now``."""
        if urgency_at is None and critical_at is None:
            return None

        # The timestamps are UTC either way: aware when read back through
        # UTCDateTime, naive before the row was flushed. Compare as aware UTC.
        def _aware(value: datetime.datetime | None) -> datetime.datetime | None:
            if value is not None and value.tzinfo is None:
                return value.replace(tzinfo=datetime.timezone.utc)
            return value

        urgency_at, critical_at, now = _aware(urgency_at), _aware(critical_at), _aware(now) or dt_now_aware()
        level: Literal["normal", "urgency", "critical"] = "normal"
        if critical_at is not None and now >= critical_at:
            level = "critical"
        elif urgency_at is not None and now >= urgency_at:
            level = "urgency"

        return cls(urgency_at=urgency_at, critical_at=critical_at, level=level)


class UserTaskWithoutNestedAssignedUserRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    title: str
    id: uuid.UUID
    lane: str | None
    lane_initiator: bool
    jsonschema: dict | None
    uischema: dict | None
    assigned_user_id: uuid.UUID | None
    assigned_to_me: bool
    assigned_delegate_user_id: uuid.UUID | None = Field(default=None)
    assigned_to_me_as_delegate: bool = Field(default=False)
    can_be_assigned_as_delegate: bool = Field(default=False)
    can_be_unassigned: bool
    can_cancel_workflow: bool
    can_delete_workflow: bool
    state_completed: bool
    data: dict | list | None
    completed_by_user_id: uuid.UUID | None = Field(default=None)
    completed_by_delegate_user_id: uuid.UUID | None = Field(default=None)
    delegate_submit_comment: str | None = Field(default=None)
    is_readonly: bool = Field(default=False)
    # Read from the task row, not from the engine: the workflow object has no history.
    completed_at: datetime.datetime | None = Field(default=None)


class UserTaskRepresentation(UserTaskWithoutNestedAssignedUserRepresentation):
    model_config = ConfigDict(from_attributes=True)
    assigned_user: UserRepresentation | None
    assigned_delegate_user: UserRepresentation | None = Field(default=None)
    completed_by_user: UserRepresentation | None = Field(default=None)
    completed_by_delegate_user: UserRepresentation | None = Field(default=None)


class ReactJsonSchemaFormData(NamedTuple):
    jsonschema: dict
    uischema: dict


class WorkflowInstanceTaskInlineRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    title: str
    assigned_user: InlineUserRepresentation | None
    assigned_delegate_user: InlineUserRepresentation | None = Field(default=None)
    completed_by_user: InlineUserRepresentation | None = Field(default=None)
    completed_by_delegate_user: InlineUserRepresentation | None = Field(default=None)
    delegate_submit_comment: str | None = Field(default=None)
    can_be_assigned_as_delegate: bool = Field(default=False)
    is_readonly: bool = Field(default=False)
    deadline: TaskDeadlineRepresentation | None = Field(default=None)


class WorkflowInstanceRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    title: str
    subtitle: str | None = Field(default_factory=lambda: None)
    is_completed: bool
    active_tasks: list[WorkflowInstanceTaskInlineRepresentation] = Field(
        default_factory=lambda: [],
    )
    completed_tasks: list[WorkflowInstanceTaskInlineRepresentation] = Field(
        default_factory=lambda: [],
    )
    completed_at: datetime.datetime | None = Field(default=None)
    created_at: datetime.datetime
    created_by: InlineUserRepresentation
    cancelled_by: InlineUserRepresentation | None = Field(default=None)
    cancel_reason: str | None = Field(default=None)
    has_task_in_error_state: bool
    is_readonly: bool = Field(default=False)
    deadline: TaskDeadlineRepresentation | None = Field(default=None)


class WorkflowInstanceWithoutTasksRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    title: str
    subtitle: str | None = Field(default_factory=lambda: None)
    is_completed: bool
    completed_at: datetime.datetime | None = Field(default=None)
    created_at: datetime.datetime
    created_by: InlineUserRepresentation
    has_task_in_error_state: bool
    is_readonly: bool = Field(default=False)


class WorkflowRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    title: str


class WorkflowPreviewRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    title: str
    subtitle: str | None = Field(default=None)

    task: UserTaskRepresentation | None


class WorkflowStatisticsRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    title: str

    active_instances: int | None = Field(default=None)
    completed_instances: int | None = Field(default=None)
    estimated_saved_mins_per_instance: int | None = Field(default=None)
    estimated_instances_per_year: int | None = Field(default=None)
    estimated_savings_per_year: float | None = Field(default=None)


class UploadedAttachmentRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    hash: str
    filename: str
    mimetype: str | None

    @field_serializer("id")
    def serialize_id(self, id: uuid.UUID, _info):
        return str(id)


@dataclasses.dataclass
class Attachment:
    id: uuid.UUID
    hash: str
    filename: str
    mimetype: str | None
    data: bytes


class WorkflowInstanceTaskAdminRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    title: str
    id: uuid.UUID
    lane: str | None
    lane_roles: list[str] | None  # new
    lane_initiator: bool
    jsonschema: dict | None
    uischema: dict | None
    assigned_user: InlineUserRepresentation | None
    assigned_delegate_user: InlineUserRepresentation | None = Field(default=None)
    triggered_by: InlineUserRepresentation | None
    completed_by_user: InlineUserRepresentation | None = Field(default=None)
    completed_by_delegate_user: InlineUserRepresentation | None = Field(default=None)
    delegate_submit_comment: str | None = Field(default=None)
    can_be_unassigned: bool
    data: dict | list | None
    state_ready: bool
    state_completed: bool
    state_error: bool
    state_cancelled: bool
    created_at: datetime.datetime | None = Field(default=None)
    completed_at: datetime.datetime | None = Field(default=None)
    workflow_instance: WorkflowInstanceWithoutTasksRepresentation  # new
    error_stacktrace: str | None = Field(default=None)
    is_readonly: bool = Field(default=False)
    deadline: TaskDeadlineRepresentation | None = Field(default=None)


TaskToUserMapping = dict[Task, uuid.UUID]


class WorkflowSpecFileRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime.datetime
    file_name: str
    file_type: str
    file_hash: str
    file_content: str | None
    file_bpmn_process_id: str


class WorkflowSpecRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime.datetime
    name: str
    version: int
    files: list[WorkflowSpecFileRepresentation]


class MessageEventDefinitionRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    event_type: str
    value: Any


class MessageSubscriptionRepresentation(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    correlation_key: str
    workflow_instance_task_id: uuid.UUID


class TaskState(BaseModel):
    title: str
    ready_counter: int
    error_counter: int


class WorkflowStateResponse(BaseModel):
    workflow_name: str
    tasks: Dict[str, TaskState]


class TimeEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    workflow_instance_id: uuid.UUID
    timer_task_id: uuid.UUID
    timer_kind: Literal["time_date", "time_duration", "time_cycle"]
    due_at: datetime.datetime
    interrupting: bool
    remaining_cycles: int | None = Field(default=None)
    expression: str | None = Field(default=None)


class ReducedWorkflowState(BaseModel):
    id: uuid.UUID
    created_at: datetime.datetime
    title: str
    name: str


class ReducedWorkflowInstanceResponse(BaseModel):
    ITEMS: List[ReducedWorkflowState]


class ProjectionFreshness(BaseModel):
    """How current a projection is that a data source reads."""

    name: str
    # rebuilding: its rows are being built anew for every workflow instance.
    # updating: the rows of some workflow instances are behind.
    # up_to_date: every workflow instance is shown as it was stored last.
    status: str


@dataclasses.dataclass(frozen=True)
class ScopeStatus:
    scope_key: str
    count: int
    highest_value: int
    last_formatted: str
    last_issued_at: datetime.datetime | None


@dataclasses.dataclass(frozen=True)
class NumberRangeSummary:
    name: str
    table: str
    workflows: list[str]
    scopes: list[ScopeStatus]


@dataclasses.dataclass(frozen=True)
class WorkflowTaskState:
    """A task that a workflow instance reached, as it is stored."""

    id: uuid.UUID
    task_name: str
    title: str | None
    lane: str | None
    position: int
    # ready, completed, error or cancelled
    status: str
    # False for a technical step such as a service task.
    is_user_task: bool
    ready_at: datetime.datetime | None
    completed_at: datetime.datetime | None
    assigned_user_id: uuid.UUID | None
    # The names are read from the profiles of the users, not stored with the task: they follow a renaming.
    assigned_user_name: str | None
    assigned_delegate_user_id: uuid.UUID | None
    completed_by_user_id: uuid.UUID | None
    completed_by_user_name: str | None
    completed_by_delegate_user_id: uuid.UUID | None
    # The data of the task as it was stored last.
    data: dict


@dataclasses.dataclass(frozen=True)
class WorkflowInstanceState:
    """The stored state of a workflow instance: what the workflow views show of it,
    its data and the tasks it reached, in the order of the workflow."""

    id: uuid.UUID
    workflow_name: str
    title: str | None
    subtitle: str | None
    # running, completed or cancelled
    status: str
    has_error: bool
    created_at: datetime.datetime
    ended_at: datetime.datetime | None
    created_by_id: uuid.UUID | None
    # Read from the profile of the user, not stored with the instance: it follows a renaming.
    created_by_name: str | None
    cancelled_by_id: uuid.UUID | None
    cancel_reason: str | None
    # Counts up every time the instance is stored.
    revision: int
    # The data of the workflow as it was stored last.
    data: dict
    tasks: tuple[WorkflowTaskState, ...]


@dataclasses.dataclass(frozen=True, eq=False)
class ProjectionDescriptor:
    name: str
    # The workflow whose instances are projected.
    workflow: str
    # Raised by the developer whenever the function derives something else than before.
    revision: int
    # The mapped classes of the tables the projection writes.
    tables: tuple[type, ...]
    # The returned rows are instances of the declared tables.
    project: Callable[[WorkflowInstanceState], Iterable[Any]]


@dataclasses.dataclass(frozen=True)
class ProjectionStatus:
    """A registered projection as an operator sees it."""

    name: str
    workflow: str
    # The revision the background work goes by; ``None`` until the application started with the projection.
    revision: int | None
    # rebuilding, updating or up_to_date
    status: str
    rebuild_started_at: datetime.datetime | None
    rebuild_finished_at: datetime.datetime | None
    # How many workflow instances the rebuild has asked for, and how many there are.
    rebuilt: int
    instances: int
    # The updates that wait, the oldest of them, and those that gave up.
    pending: int
    oldest_pending_since: datetime.datetime | None
    failed: int
    last_success_at: datetime.datetime | None


@dataclasses.dataclass(frozen=True)
class CourseStep:
    """A step in the course of a workflow instance."""

    task_id: uuid.UUID
    title: str
    lane: str | None
    # ready, completed, error or cancelled
    status: str
    # False for a technical step; those appear only when they failed.
    is_user_task: bool
    # Empty for a task that became ready before this was recorded.
    ready_at: datetime.datetime | None = None
    completed_at: datetime.datetime | None = None
    assigned_user_name: str | None = None
    completed_by_user_name: str | None = None
    # The delegate who took the task over, or completed it, for that user.
    assigned_delegate_user_name: str | None = None
    completed_by_delegate_user_name: str | None = None


@dataclasses.dataclass(frozen=True)
class InstanceCourse:
    """The visible steps and the completed tasks whose forms this source offers."""

    steps: list[CourseStep]
    form_tasks: frozenset[uuid.UUID]


@dataclasses.dataclass(frozen=True)
class CompletedForm:
    """The form of a completed user task with what was submitted, for reading only."""

    task_id: uuid.UUID
    title: str
    jsonschema: dict
    uischema: dict
    data: dict


# Data source records and version history.
DisplayType = Literal["string", "number", "decimal", "boolean", "datetime", "date", "file"]
# What an aggregate measures, the spans of time it groups by, and how a chart draws it.
Measure = Literal["count", "sum", "avg"]
Bucket = Literal["day", "week", "month", "year"]
ChartKind = Literal["bar", "line"]


class FileRef(BaseModel):
    """A single file reference stored in a ``file`` field's JSON metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: str | None = None
    hash: str | None = None
    filename: str | None = None
    mimetype: str | None = None


class FieldSchema(BaseModel):
    """How a field of the records is shown."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    label: str
    type: DisplayType
    format: str | None = None
    # The labels of the values the field can hold, by value as text. A value without one is shown as it is.
    values: dict[str, str] | None = None
    nullable: bool
    primary_key: bool
    virtual: bool = False
    sortable: bool = False
    filterable: bool = False


class ActionSchema(BaseModel):
    """A follow-up workflow that can be started from a row (client-relevant bits only)."""

    model_config = ConfigDict(from_attributes=True)

    key: str
    label: str
    target: str


class DataModelSchema(BaseModel):
    """The description of the records of a data source: its name, label and fields."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    # The label of the source, or its name where it declares none.
    label: str
    fields: list[FieldSchema]
    # Whether the source declares follow-up workflows. Stable for the source, so a
    # client can show the column for them whatever the loaded page holds.
    has_actions: bool = False


class RowResponse(BaseModel):
    """A single row plus the follow-up workflows available on it."""

    model_config = ConfigDict(from_attributes=True)

    # Identifies the record: the declared key of the data source.
    key: str
    data: dict[str, Any]
    actions: list[ActionSchema] = []




class RecordsResponse(PaginatedDataSchema[RowResponse]):
    """One page of the records of a data source (``ITEMS``/``COUNT``), with their description."""

    model: DataModelSchema
    # How current the projections are that the source reads.
    projections: list[ProjectionFreshness] = Field(default_factory=list)
    # The data model whose records the source delivers. Such records open with their versions and files.
    data_model: str | None = None


class AggregateGroup(BaseModel):
    """The value of an aggregate for one group of records."""

    # What the records of the group share: a value of the group field, or a time
    # bucket as text. ``None`` without grouping, and for records without a value.
    group: Any = None
    value: float | int | None


class AggregateResponse(BaseModel):
    """A count, sum or average over the records of a data source."""

    # One entry per group; without grouping a single entry for all records.
    groups: list[AggregateGroup]
    # Whether the source has more groups than these.
    more: bool = False
    # How a value is shown: as the measured field is, or as a plain number for a count.
    value_type: DisplayType
    value_format: str | None = None
    # How a group is shown, unless it is a time bucket.
    group_type: DisplayType | None = None
    # The labels of the groups, where the group field declares labels for its values.
    group_values: dict[str, str] | None = None
    # How current the projections are that the source reads.
    projections: list[ProjectionFreshness] = Field(default_factory=list)


class VersionEntry(BaseModel):
    """One version of a record: its serialized fields plus metadata guaranteed
    regardless of the declared display fields (the version detail page needs a
    date and an action label per version)."""

    model_config = ConfigDict(from_attributes=True)

    data: dict[str, Any]
    created_at: datetime.datetime | None = None
    action: str | None = None  # what the producing workflow did (CREATE/UPDATE)


class VersionChainResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    versions: list[VersionEntry]
    model: DataModelSchema
    # Follow-up workflows available on the current (head) version for this user —
    # the detail page offers them just like the table does per row.
    actions: list[ActionSchema] = []


# Page blocks and navigation.


class SelectOption(BaseModel):
    value: str
    label: str


class SelectBlock(BaseModel):
    """An input with a fixed set of options. ``value`` is the option in effect."""

    type: Literal["select"] = "select"
    key: str
    label: str
    options: list[SelectOption]
    value: str


class TextBlock(BaseModel):
    """An input for a line of text. ``value`` is the text in effect; a longer text than ``max_length`` is not accepted."""

    type: Literal["text"] = "text"
    key: str
    label: str
    value: str
    max_length: int


class DateBlock(BaseModel):
    """An input for a day. ``value`` is the day in effect, if any."""

    type: Literal["date"] = "date"
    key: str
    label: str
    value: datetime.date | None


class CheckboxBlock(BaseModel):
    """An input that is on or off. ``value`` is whether it is on."""

    type: Literal["checkbox"] = "checkbox"
    key: str
    label: str
    value: bool


class TabsBlock(BaseModel):
    """A row of tabs. ``value`` is the tab in effect; the blocks that follow are its content."""

    type: Literal["tabs"] = "tabs"
    key: str
    options: list[SelectOption]
    value: str


class HeadingBlock(BaseModel):
    type: Literal["heading"] = "heading"
    text: str


class ParagraphBlock(BaseModel):
    """A text for the reader: a hint or an explanation. Plain text, shown as it is."""

    type: Literal["paragraph"] = "paragraph"
    text: str


class TableBlock(BaseModel):
    """A table widget. The client fetches the records of ``source`` with ``params``."""

    type: Literal["table"] = "table"
    key: str
    # What stands above the table, if anything.
    title: str | None
    source: str
    params: dict[str, Any]
    # The fields to show, in this order. Without it: every field of the source.
    columns: list[str] | None
    selectable: bool | Literal["detail"]
    search: bool
    page_size: int
    # The order while the user has not chosen one, as ``<field>.asc`` or ``<field>.desc``.
    sort: str | None
    # The key of the selected record, if the source delivers it to the user.
    selected: str | None
    # Whether the user can download the records as CSV.
    export: bool = False


class CurrentRecordBlock(BaseModel):
    type: Literal["current_record"] = "current_record"
    source: str
    record: str
    params: dict[str, Any]
    fields: list[str] | None = None


class KeyFigureBlock(BaseModel):
    """One number over the records of ``source``. The client fetches it as an aggregate."""

    type: Literal["key_figure"] = "key_figure"
    label: str
    source: str
    params: dict[str, Any]
    measure: Measure
    # The field a sum or an average measures.
    field: str | None


class ChartBlock(BaseModel):
    """A chart with one value per group of records. The client fetches the groups as an aggregate."""

    type: Literal["chart"] = "chart"
    title: str | None
    kind: ChartKind
    source: str
    params: dict[str, Any]
    measure: Measure
    field: str | None
    # The field whose values form the groups.
    group_by: str
    # Set if the groups are spans of time.
    bucket: Bucket | None


class TaskFormReference(BaseModel):
    """Where the client fetches the read-only form of a completed user task."""

    source: str
    params: dict[str, Any]
    instance: str
    task: str


class TimelineItem(BaseModel):
    """Something that happened, or is going on, in a timeline."""

    title: str
    subtitle: str | None = None
    person: str | None = None
    # The person for whom ``person`` acted, if a delegate did the work.
    on_behalf_of: str | None = None
    # ready, completed, error or cancelled
    state: str | None = None
    at: datetime.datetime | None = None
    until: datetime.datetime | None = None
    # The form that was submitted here. The client offers to open it.
    form: TaskFormReference | None = None


class TimelineBlock(BaseModel):
    type: Literal["timeline"] = "timeline"
    title: str | None
    items: list[TimelineItem]
    # What stands in place of the items while there are none.
    empty: str | None = None


class TaskFormBlock(BaseModel):
    """The read-only form of a completed user task. The client fetches it with ``form``."""

    type: Literal["task_form"] = "task_form"
    title: str | None
    form: TaskFormReference


class TaskFormResponse(BaseModel):
    """A completed form: its schemas, made read-only, and what was submitted."""

    task_id: str
    title: str
    jsonschema: dict[str, Any]
    uischema: dict[str, Any]
    data: dict[str, Any]


class StartWorkflowBlock(BaseModel):
    """A button that starts a workflow. The client starts it through the workflow BFF."""

    type: Literal["start_workflow"] = "start_workflow"
    workflow: str
    label: str


class StartedWorkflowResponse(BaseModel):
    workflow_instance_id: str


class ColumnsBlock(BaseModel):
    """Blocks side by side: the blocks of each column, from left to right."""

    type: Literal["columns"] = "columns"
    columns: list[list["Block"]]
    # How wide each column is against the others.
    widths: list[int]


class ExpanderBlock(BaseModel):
    """A section the user opens and closes: its label, and the blocks inside it."""

    type: Literal["expander"] = "expander"
    label: str
    # Whether the section is open when the page is first shown.
    expanded: bool
    blocks: list["Block"]


Block = Annotated[
    SelectBlock
    | TextBlock
    | DateBlock
    | CheckboxBlock
    | TabsBlock
    | HeadingBlock
    | ParagraphBlock
    | TableBlock
    | CurrentRecordBlock
    | KeyFigureBlock
    | ChartBlock
    | TimelineBlock
    | TaskFormBlock
    | StartWorkflowBlock
    | ColumnsBlock
    | ExpanderBlock,
    Field(discriminator="type"),
]
ColumnsBlock.model_rebuild()
ExpanderBlock.model_rebuild()


class PageResponse(BaseModel):
    name: str
    title: str
    blocks: list[Block]
    # The zone in which date inputs and charts over time count days (setting TIME_ZONE).
    time_zone: str


class AreaEntryResponse(BaseModel):
    kind: Literal["page", "workflow_start"]
    # The name of the page or the workflow.
    target: str
    label: str


class AreaResponse(BaseModel):
    """An area of the menu with the entries the user may use."""

    id: str
    label: str | None
    entries: list[AreaEntryResponse]
    # The workflows the area is about: those it starts, and those its pages show.
    workflows: list[str] = []
