# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""The records, fields and versions returned by a data source.

Built from what a data source declares (``FieldDef``, ``ActionDef``), never
written in parallel, and without the functions of the declaration.
"""

from __future__ import annotations

import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from actidoo_wfe.helpers.schema import PaginatedDataSchema
from actidoo_wfe.wf.types import ProjectionFreshness

DisplayType = Literal["string", "number", "decimal", "boolean", "datetime", "date", "file"]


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
