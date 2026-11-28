# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""What a rendered page looks like on the wire: a list of blocks.

The names of the block types are stable. A client that meets a type it does not
know shows a placeholder.
"""

import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field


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
    selectable: bool
    search: bool
    page_size: int
    # The order while the user has not chosen one, as ``<field>.asc`` or ``<field>.desc``.
    sort: str | None
    # The key of the selected record, if the source delivers it to the user.
    selected: str | None
    # Whether the user can download the records as CSV.
    export: bool = False


class KeyFigureBlock(BaseModel):
    """One number over the records of ``source``. The client fetches it as an aggregate."""

    type: Literal["key_figure"] = "key_figure"
    label: str
    source: str
    params: dict[str, Any]
    # count, sum or avg
    measure: str
    # The field a sum or an average measures.
    field: str | None


class ChartBlock(BaseModel):
    """A chart with one value per group of records. The client fetches the groups as an aggregate."""

    type: Literal["chart"] = "chart"
    title: str | None
    # bar or line
    kind: str
    source: str
    params: dict[str, Any]
    measure: str
    field: str | None
    # The field whose values form the groups.
    group_by: str
    # day, week, month or year, if the groups are spans of time.
    bucket: str | None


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
    | TabsBlock
    | HeadingBlock
    | ParagraphBlock
    | TableBlock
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
