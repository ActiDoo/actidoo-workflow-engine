# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Register data sources and query the records, aggregates and workflow data they expose to a user."""

from __future__ import annotations

import csv
import datetime
import inspect
import io
import json
import logging
import re
import typing
import uuid
import zoneinfo
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from typing import Any, TypeVar

import pydantic
import sqlalchemy as sa
from sqlalchemy import ColumnElement, Row, Select, Subquery, Table, exists, false, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ClauseElement, ColumnClause, TextClause
from sqlalchemy.sql.expression import SelectBase
from sqlalchemy.sql.selectable import TableClause

from actidoo_wfe.database import FlexibleUuid, JSONBlob, UTCDateTime, ZlibJSONBlob
from actidoo_wfe.i18n import is_catalog_registered, translate_label
from actidoo_wfe.settings import settings
from actidoo_wfe.storage import FileContent
from actidoo_wfe.venusian_scan import register_on_scan
from actidoo_wfe.wf import repository_data_model, service_form, views
from actidoo_wfe.wf.exceptions import DataModelNotFoundError, DataSourceNotFoundError, DataSourceParameterError, DataSourceRecordNotFoundError, DataSourceResourceError
from actidoo_wfe.wf.models import DataProjectionState, WorkflowManagedMixin, workflow_view_instances, workflow_view_user_tasks
from actidoo_wfe.wf.registry_data_model import data_model_registry
from actidoo_wfe.wf.repository_projection import freshness
from actidoo_wfe.wf.service_projections import projection_registry
from actidoo_wfe.wf.service_workflow import get_allowed_workflow_names_to_start
from actidoo_wfe.wf.types import (
    ActionSchema,
    AggregateGroup,
    AggregateResponse,
    Bucket,
    CompletedForm,
    DataModelSchema,
    DisplayType,
    FieldSchema,
    InstanceCourse,
    Measure,
    RecordsResponse,
    RowResponse,
    UserRepresentation,
    VersionChainResponse,
    VersionEntry,
)

log = logging.getLogger(__name__)


@dataclass
class FieldDef:
    """A field of the records of a data source, as a page shows it.

    ``name`` is a column of the query result. ``type`` and ``format`` say how a
    value is shown; what is not declared follows from the column. ``label`` is
    a gettext msgid: it is translated with the catalog that the source names
    and shown as it is where there is no translation.

    ``values`` gives the values of the field their labels, for a field that
    holds one of a few codes: ``{"running": "Running"}``. A label is a msgid
    like ``label``. A value without one is shown as it is stored. The stored
    value stays what is sorted, filtered, searched and exported.

    A field of the type ``file`` names a file field of the data model whose
    records the source delivers. It is no column of the query result.
    """

    name: str
    label: str | None = None
    type: DisplayType | None = None
    # A hint the type cannot express, for example "currency:EUR".
    format: str | None = None
    # The labels of the values the field can hold, by value as text.
    values: dict[str, str] | None = None


@dataclass
class ActionDef:
    """A follow-up workflow that a record of a data source can start.

    ``row_filter`` decides which records offer the action. It has the shape
    ``(query, db, user) -> query`` and narrows a query over the keys of the
    records; a field of the record is named with ``sqlalchemy.column("<field>")``.
    ``payload`` gets the record and returns the data the workflow starts with.
    """

    key: str
    # A gettext msgid, translated like ``FieldDef.label``.
    label: str
    # The name of the workflow to start.
    target: str
    row_filter: Callable[[Select, Session, UserRepresentation], Select] | None = None
    payload: Callable[[Row], dict] | None = None


def requires_role(*roles: str) -> Callable[[Select, Session, UserRepresentation], Select]:
    """A row filter that keeps every row if the user has one of the roles, and none otherwise.

    Chain a ``.where(...)`` after it for "the role and a condition of the record".
    """

    def _filter(query: Select, db: Session, user: UserRepresentation) -> Select:
        if user.roles & set(roles):
            return query
        return query.where(false())

    return _filter


_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


# eq=False: a descriptor is compared and hashed by identity, like a data model's.
@dataclass(frozen=True, eq=False)
class DataSourceDescriptor:
    name: str
    # (resources, user, **parameters) -> Select
    query: Callable
    # Built from the keyword-only arguments of ``query``; validates what a consumer passes.
    parameters: type[pydantic.BaseModel]
    workflows: tuple[str, ...]
    data_models: tuple[str, ...]
    projections: tuple[str, ...]
    # The result column that identifies a record.
    key: str
    # The result column that holds the id of the record's workflow instance.
    instance_key: str | None
    # Whether who gets a record may also read the completed forms of its workflow instance.
    task_data: bool
    fields: tuple[FieldDef, ...]
    # The follow-up workflows a record can start.
    actions: tuple[ActionDef, ...]
    label: str | None
    catalog: str | None
    # The data model whose records the source delivers. ``key`` then holds the id of the record.
    model: str | None = None

    def translated_label(self, locale: str | None) -> str | None:
        return translate_label(self.label, self.catalog, locale) if self.label else None

    def model_table(self, name: str) -> Table:
        if name not in self.data_models:
            raise DataSourceResourceError(f"Data source '{self.name}' does not declare the data model '{name}'.")
        try:
            return data_model_registry.get(name).model_class.__table__
        except DataModelNotFoundError:
            raise DataSourceResourceError(f"Unknown data model '{name}'.") from None


class Resources:
    """The tables and workflow views a data source may query for one request.

    It remembers the selects it hands out, so that the check of the query can
    tell them from the tables behind them.
    """

    def __init__(self, source: DataSourceDescriptor) -> None:
        self._source = source
        self._limited_views: list[Select] = []

    @cached_property
    def workflow_instances(self) -> Subquery:
        return self._limited(workflow_view_instances, "workflow_instances")

    @cached_property
    def user_tasks(self) -> Subquery:
        return self._limited(workflow_view_user_tasks, "user_tasks")

    def workflow_instances_of(self, user: UserRepresentation) -> Subquery:
        view = workflow_view_instances
        return self._limited(view, "workflow_instances_of_user", view.c.id.in_(views.participant_instance_ids(user)))

    def model(self, name: str) -> Table:
        return self._source.model_table(name)

    def projection(self, name: str, table: type | None = None) -> Table:
        tables = self._projection(name).tables
        chosen = tables[0] if table is None and len(tables) == 1 else table
        if chosen not in tables:
            raise DataSourceResourceError(f"Data source '{self._source.name}': name one of the tables of the projection '{name}': {', '.join(model.__name__ for model in tables)}.")
        return chosen.__table__

    def projection_state(self, name: str) -> Subquery:
        self._projection(name)
        state = DataProjectionState
        of_projection = select(state.workflow_instance_id, state.status, state.processed_revision, state.processed_projection_revision, state.processed_at).where(state.projection == name)
        self._limited_views.append(of_projection)
        return of_projection.subquery(f"{name}_state")

    def _projection(self, name: str):
        if name not in self._source.projections:
            raise DataSourceResourceError(f"Data source '{self._source.name}' does not declare the projection '{name}'.")
        return projection_registry.get(name)

    def _limited(self, view: Table, name: str, *conditions: ColumnElement) -> Subquery:
        if not self._source.workflows:
            raise DataSourceResourceError(f"Data source '{self._source.name}' declares no workflows.")
        limited = select(view).where(view.c.workflow_name.in_(self._source.workflows), *conditions)
        self._limited_views.append(limited)
        return limited.subquery(name)


class DataSourceRegistry:
    def __init__(self) -> None:
        self._sources: dict[str, DataSourceDescriptor] = {}

    def register(self, descriptor: DataSourceDescriptor) -> None:
        existing = self._sources.setdefault(descriptor.name, descriptor)
        if existing.query is not descriptor.query:
            raise ValueError(f"Data source '{descriptor.name}' is already registered with another function ({existing.query.__module__}.{existing.query.__qualname__})")

    def get(self, name: str) -> DataSourceDescriptor:
        try:
            return self._sources[name]
        except KeyError:
            raise DataSourceNotFoundError(f"Data source '{name}' is not registered. Available: {sorted(self._sources)}") from None

    def all(self) -> list[DataSourceDescriptor]:
        return list(self._sources.values())

    def validate(self, *, workflow_exists: Callable[[str], bool]) -> list[str]:
        """An error for every source that names something unknown.

        Run once everything is scanned: a workflow, a data model or a catalog may
        be registered after the source that names it.
        """
        errors: list[str] = []
        known_projections = {projection.name for projection in projection_registry.all()}
        for source in self.all():
            for workflow in source.workflows:
                if not workflow_exists(workflow):
                    errors.append(f"Data source '{source.name}' declares the unknown workflow '{workflow}'.")
            for data_model in source.data_models:
                try:
                    model = data_model_registry.get(data_model)
                except DataModelNotFoundError:
                    errors.append(f"Data source '{source.name}' declares the unknown data model '{data_model}'.")
                    continue
                if data_model == source.model and not issubclass(model.model_class, WorkflowManagedMixin):
                    errors.append(f"Data source '{source.name}' delivers the records of '{source.model}', which is no workflow-managed data model (WorkflowManagedMixin).")
            for projection in source.projections:
                if projection not in known_projections:
                    errors.append(f"Data source '{source.name}' declares the unknown projection '{projection}'.")
            for action in source.actions:
                if not workflow_exists(action.target):
                    errors.append(f"Data source '{source.name}' action '{action.key}' targets the unknown workflow '{action.target}'.")
            if source.catalog is not None and not is_catalog_registered(source.catalog):
                errors.append(f"Data source '{source.name}' names the unknown catalog '{source.catalog}'.")
        return errors

    def clear(self) -> None:
        self._sources.clear()


data_source_registry = DataSourceRegistry()


def _parameters_model(name: str, query: Callable) -> type[pydantic.BaseModel]:
    """The validation model for the keyword-only arguments of a source function."""
    parameters = list(inspect.signature(query).parameters.values())
    positional = [p for p in parameters if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    if len(positional) != 2 or any(p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) for p in parameters):
        raise TypeError(
            f"Data source '{name}': the function takes the resources and the user, then its parameters as keyword-only arguments, for example (src, user, *, status: str | None = None).",
        )
    keyword_only = [parameter for parameter in parameters if parameter.kind is parameter.KEYWORD_ONLY]
    # Only the types of the parameters are resolved. The types of the resources, of the
    # user and of the query are for editors and need not exist at runtime.
    function = inspect.unwrap(query)
    annotations = getattr(function, "__annotations__", {})
    declared = type("Parameters", (), {"__annotations__": {parameter.name: annotations[parameter.name] for parameter in keyword_only if parameter.name in annotations}})
    hints = typing.get_type_hints(declared, globalns=getattr(function, "__globals__", {}))
    fields: dict[str, typing.Any] = {}
    for parameter in keyword_only:
        if parameter.name not in hints:
            raise TypeError(f"Data source '{name}': the parameter '{parameter.name}' needs a type.")
        fields[parameter.name] = (hints[parameter.name], ... if parameter.default is parameter.empty else parameter.default)
    return pydantic.create_model(f"{name}Parameters", __config__=pydantic.ConfigDict(extra="forbid"), **fields)


# A decorated function stays what it is, with its signature.
_SourceFunction = TypeVar("_SourceFunction", bound=Callable[..., SelectBase])


def register_data_source(
    *,
    name: str,
    fields: list[FieldDef],
    key: str | None = None,
    model: str | None = None,
    workflows: list[str] | None = None,
    data_models: list[str] | None = None,
    projections: list[str] | None = None,
    instance_key: str | None = None,
    task_data: bool = False,
    actions: list[ActionDef] | None = None,
    label: str | None = None,
    catalog: str | None = None,
) -> Callable[[_SourceFunction], _SourceFunction]:
    """Decorator that registers a function as a data source.

    Usage::

        @register_data_source(
            name="open_orders",
            workflows=["OrderApproval"],
            key="id",
            instance_key="id",
            fields=[FieldDef("title", label="Order"), FieldDef("created_at", label="Created")],
        )
        def open_orders(src: Resources, user: UserRepresentation, *, status: str | None = None) -> Select:
            instances = src.workflow_instances
            query = select(instances.c.id, instances.c.title, instances.c.created_at)
            query = query.where(instances.c.created_by_id == user.id)
            if status is not None:
                query = query.where(instances.c.status == status)
            return query

    The function returns the query for one user. Whatever it leaves out, that
    user cannot read through this source. ``src`` offers what the source
    declares: the workflow views limited to ``workflows``, the tables of
    ``data_models`` and the tables of ``projections``. The keyword-only arguments
    are the parameters a consumer may pass; each needs a type.

    ``key`` names the result column that identifies a record, ``instance_key``
    the one that holds the id of its workflow instance. ``fields`` describe the
    result columns for display. Labels are translated with ``catalog``
    (``actidoo_wfe.i18n.register_catalog``).

    With ``model`` the source delivers the records of that data model, one row
    for each: the current version, as ``is_current`` marks it. ``key`` is then
    the ``id`` of the record, and a page can show the versions and the files of
    a record. A field of the type ``file`` names a file field of the model.

    With ``task_data`` the source grants more than its records: whoever gets a
    record may read the completed forms of its workflow instance, with their
    files. It needs ``instance_key``.

    ``actions`` are follow-up workflows that a record can start
    (``ActionDef``). ``row_filter`` narrows a query over
    the keys of the records to those that offer the action; a field of the
    record is named with ``sqlalchemy.column("<field>")``. ``payload`` gets the
    record and returns the data the workflow starts with.
    """
    workflows = list(workflows or [])
    data_models = list(data_models or [])
    projections = list(projections or [])
    if model is not None:
        key = key or "id"
        if model not in data_models:
            data_models.append(model)
    if key is None:
        raise ValueError(f"Data source '{name}': name the key, the result column that identifies a record.")
    if not _NAME.fullmatch(name):
        raise ValueError(f"Data source '{name}': the name starts with a letter and holds letters, digits and underscores only.")
    if not workflows and not data_models and not projections:
        raise ValueError(f"Data source '{name}': declare the workflows, the data models or the projections the source reads.")
    if instance_key is not None and not workflows:
        raise ValueError(f"Data source '{name}': instance_key needs the workflows the instances belong to.")
    if task_data and instance_key is None:
        raise ValueError(f"Data source '{name}': task_data needs instance_key, the column with the workflow instance of a record.")
    field_names = [field.name for field in fields]
    if len(set(field_names)) != len(field_names):
        raise ValueError(f"Data source '{name}': a field is declared twice.")
    for field in fields:
        if field.type == "file" and model is None:
            raise ValueError(f"Data source '{name}': the file field '{field.name}' needs the data model whose records the source delivers (model=...).")
    actions = list(actions or [])
    if len({action.key for action in actions}) != len(actions):
        raise ValueError(f"Data source '{name}': an action key is declared twice.")

    def decorator(query: _SourceFunction) -> _SourceFunction:
        descriptor = DataSourceDescriptor(
            name=name,
            query=query,
            parameters=_parameters_model(name, query),
            workflows=tuple(workflows),
            data_models=tuple(data_models),
            projections=tuple(projections),
            key=key,
            instance_key=instance_key,
            task_data=task_data,
            fields=tuple(fields),
            actions=tuple(actions),
            label=label,
            catalog=catalog,
            model=model,
        )

        register_on_scan(lambda: data_source_registry.register(descriptor), query)
        return query

    return decorator


def display_type(col_type) -> DisplayType:
    """Map a SQLAlchemy column type to a frontend display type.

    Order matters: the JSON blobs report ``python_type == str`` and must be
    caught before the generic ``python_type`` fallback. ``file`` is never
    inferred — it must be declared explicitly via ``FieldDef(type="file")``.
    """
    if isinstance(col_type, (JSONBlob, ZlibJSONBlob)):
        return "string"
    if isinstance(col_type, FlexibleUuid):
        return "string"
    if isinstance(col_type, (UTCDateTime, sa.DateTime, sa.TIMESTAMP)):
        return "datetime"
    if isinstance(col_type, sa.Date):
        return "date"
    if isinstance(col_type, sa.Boolean):
        return "boolean"
    if isinstance(col_type, sa.Float):
        return "number"
    if isinstance(col_type, sa.Numeric):
        return "decimal"
    if isinstance(col_type, sa.Integer):
        return "number"
    try:
        python_type = col_type.python_type
    except NotImplementedError:
        return "string"
    if python_type is uuid.UUID:
        return "string"
    if python_type is bool:
        return "boolean"
    if python_type is Decimal:
        return "decimal"
    if python_type in (int, float):
        return "number"
    if python_type is datetime.datetime:
        return "datetime"
    if python_type is datetime.date:
        return "date"
    if python_type is str:
        return "string"
    log.warning("No display-type mapping for column type %r; defaulting to 'string'", col_type)
    return "string"


def serialize_value(value: Any, display: DisplayType | None = None) -> Any:
    """Convert a value to a JSON-safe representation for the given display type."""
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def filter_type(col, override_type: DisplayType | None) -> type | None:
    """The filterable value type of a delivered column, preserving UUIDs and dates."""
    if override_type == "file":
        return None
    col_type = col.type
    if isinstance(col_type, FlexibleUuid):
        return uuid.UUID
    if isinstance(col_type, (UTCDateTime, sa.DateTime, sa.TIMESTAMP, sa.Date)):
        return datetime.date
    if isinstance(col_type, sa.Boolean):
        return bool
    if isinstance(col_type, sa.Integer):
        return int
    if isinstance(col_type, sa.String):
        return str
    try:
        python_type = col_type.python_type
    except NotImplementedError:
        python_type = None
    if python_type is uuid.UUID:
        return uuid.UUID
    if python_type is str:
        return str
    if python_type is bool:
        return bool
    if python_type is int:
        return int
    return None


def _neutralize_formula(text: str) -> str:
    """Defang CSV/formula injection: a cell that a spreadsheet would evaluate as a
    formula (leading ``=``, ``+``, ``-``, ``@`` after optional whitespace) is
    prefixed with an apostrophe so Excel/Sheets treat it as literal text.

    Applied to every exported cell, so it is model-agnostic — exported values come
    from workflow forms and are attacker-controllable.
    """
    if text and text.lstrip()[:1] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def _csv_cell(value: Any) -> str:
    """Flatten a serialized value to a single, formula-safe CSV cell."""
    if value is None:
        return ""
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):  # file refs
                parts.append(str(item.get("filename") or item.get("hash") or ""))
            else:
                parts.append(str(item))
        return _neutralize_formula(", ".join(parts))
    if isinstance(value, dict):
        return _neutralize_formula(json.dumps(value, ensure_ascii=False))
    return _neutralize_formula(str(value))


def csv_text(header: list[str], rows: list[list[Any]]) -> str:
    """A CSV of serialized values under a header line, every cell safe against formulas."""
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_csv_cell(value) for value in row])
    return output.getvalue()


def check_resources(statement: ClauseElement, *, source_name: str, tables: frozenset[str], trusted: tuple[ClauseElement, ...]) -> None:
    """Raise unless ``statement`` reads only ``tables`` and the ``trusted`` selects.

    ``trusted`` are the selects the resources of the source hand out, such as the
    workflow views limited to the declared workflows. They are accepted as a
    whole. The tables behind them are not: reading one directly is rejected.
    """
    # Keyed by identity; the values keep the elements alive so that no id is reused.
    seen: dict[int, ClauseElement] = {}
    pending: list[ClauseElement] = [statement]
    while pending:
        element = pending.pop()
        if id(element) in seen or any(element is select for select in trusted):
            continue
        seen[id(element)] = element
        # "*" is what SQLAlchemy itself writes for count() and exists().
        if isinstance(element, TextClause) or (isinstance(element, ColumnClause) and element.is_literal and element.name != "*"):
            raise DataSourceResourceError(
                f"Data source '{source_name}': the query contains SQL written as text ({str(element)!r}). Build it from the resources of the source instead.",
            )
        if isinstance(element, TableClause):
            if element.name not in tables:
                raise DataSourceResourceError(
                    f"Data source '{source_name}': the query reads '{element.name}', which the source does not declare.",
                )
            continue
        table = getattr(element, "table", None)
        if isinstance(table, ClauseElement):
            pending.append(table)
        pending.extend(element.get_children())


def _declared_tables(source: DataSourceDescriptor) -> frozenset[str]:
    models = [source.model_table(name).name for name in source.data_models]
    projected = [table.__table__.name for name in source.projections for table in projection_registry.get(name).tables]
    return frozenset(models + projected)


def _records(user: UserRepresentation, source: DataSourceDescriptor, params: dict) -> Subquery:
    """The records of the source for this user, as something to select from."""
    try:
        arguments = dict(source.parameters.model_validate(params))
    except pydantic.ValidationError as error:
        raise DataSourceParameterError(source.name, error.errors(include_url=False, include_context=False)) from None
    # A time without a zone, such as a day the user chose, is a time of the deployment's zone.
    zone = zoneinfo.ZoneInfo(settings.time_zone)
    for name, value in arguments.items():
        if isinstance(value, datetime.datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=zone)
            arguments[name] = value.astimezone(datetime.timezone.utc)

    resources = Resources(source)
    statement = source.query(resources, user, **arguments)
    if not isinstance(statement, SelectBase):
        raise DataSourceResourceError(f"Data source '{source.name}': the function must return a select.")
    check_resources(statement, source_name=source.name, tables=_declared_tables(source), trusted=tuple(resources._limited_views))

    records = statement.subquery("records")
    for column in (source.key, source.instance_key):
        if column is not None and column not in records.c:
            raise DataSourceResourceError(f"Data source '{source.name}': the query result has no column '{column}'.")
    return records


def _described_columns(source: DataSourceDescriptor, records: Subquery) -> list[tuple[FieldDef, ColumnElement]]:
    """The declared fields that the query delivered, in declared order."""
    return [(field, records.c[field.name]) for field in source.fields if field.name in records.c]


def _value_labels(source: DataSourceDescriptor, field: FieldDef, locale: str | None) -> dict[str, str] | None:
    """The labels the field declares for its values, in the language of the user."""
    return {value: translate_label(label, source.catalog, locale) for value, label in field.values.items()} if field.values else None


def _schema(source: DataSourceDescriptor, columns: list[tuple[FieldDef, ColumnElement]], locale: str | None) -> DataModelSchema:
    """The delivered fields in declared order. A file field has no column: it is not sorted or filtered."""
    delivered = {field.name: column for field, column in columns}
    return DataModelSchema(
        name=source.name,
        label=source.translated_label(locale) or source.name,
        fields=[
            FieldSchema(
                name=field.name,
                label=translate_label(field.label, source.catalog, locale) if field.label else field.name,
                type=field.type or display_type(delivered[field.name].type),
                format=field.format,
                values=_value_labels(source, field, locale),
                nullable=bool(getattr(delivered.get(field.name), "nullable", True)),
                primary_key=field.name == source.key,
                virtual=field.type == "file",
                sortable=field.name in delivered,
                filterable=field.name in delivered and filter_type(delivered[field.name], field.type) is not None,
            )
            for field in source.fields
            if field.name in delivered or field.type == "file"
        ],
        has_actions=bool(source.actions),
    )


def _file_fields(source: DataSourceDescriptor) -> list[str]:
    return [field.name for field in source.fields if field.type == "file"]


def _record_data(source: DataSourceDescriptor, row: Any, columns: list[tuple[FieldDef, ColumnElement]], version: int | None, files: dict[str, list[dict]]) -> dict[str, Any]:
    """What a record shows. A record of a data model also names its version, by which its files are addressed."""
    data = {field.name: serialize_value(row[field.name]) for field, _ in columns}
    if source.model is not None:
        data["version"] = version
        data.update({name: files.get(name, []) for name in _file_fields(source)})
    return data


def _records_data(db: Session, source: DataSourceDescriptor, columns: list[tuple[FieldDef, ColumnElement]], rows: list) -> list[dict[str, Any]]:
    """What each of these records shows, with the files of its current version."""
    versions, files = {}, {}
    if source.model and rows:
        versions = repository_data_model.current_versions(db, source.model_table(source.model), [row[source.key] for row in rows])
        files = repository_data_model.record_files(db, source.model, list(versions.items()), _file_fields(source))
    return [_record_data(source, row, columns, versions.get(row[source.key]), files.get((row[source.key], versions.get(row[source.key])), {})) for row in rows]


def _key_value(column: ColumnElement, key: str) -> Any:
    """``key`` as the column compares it; ``None`` when it cannot be one of its values."""
    try:
        python_type = uuid.UUID if isinstance(column.type, FlexibleUuid) else column.type.python_type
    except NotImplementedError:
        return key
    try:
        if python_type is uuid.UUID:
            return uuid.UUID(key)
        if python_type is int:
            return int(key)
    except ValueError:
        return None
    return key


def _offering(db: Session, user: UserRepresentation, source: DataSourceDescriptor, records: Subquery, action: ActionDef, keys: list) -> Select:
    """The keys among ``keys`` whose records offer the action to the user."""
    key = records.c[source.key]
    query = select(key).where(key.in_(keys))
    if action.row_filter is not None:
        query = action.row_filter(query, db, user)
        # The filter is extension code as well: it reads the records and what the source declares.
        check_resources(query, source_name=source.name, tables=_declared_tables(source), trusted=(records.element,))
    return query


def _actions_by_key(db: Session, user: UserRepresentation, source: DataSourceDescriptor, records: Subquery, keys: list) -> dict[Any, list[ActionSchema]]:
    """The follow-up workflows each of these records offers the user. One query per action.

    Only those the user may start. A record whose key names several records offers none, as none could start.
    """
    offered: dict[Any, list[ActionSchema]] = {key: [] for key in keys}
    startable = set(get_allowed_workflow_names_to_start(user))
    actions = [action for action in source.actions if action.target in startable]
    if not keys or not actions:
        return offered
    key = records.c[source.key]
    shared = set(db.scalars(select(key).where(key.in_(keys)).group_by(key).having(func.count() > 1)))
    keys = [key for key in keys if key not in shared]
    for action in actions:
        schema = ActionSchema(key=action.key, label=translate_label(action.label, source.catalog, user.locale), target=action.target)
        for key in db.scalars(_offering(db, user, source, records, action, keys)):
            offered[key].append(schema)
    return offered


@dataclass(frozen=True)
class SourceRecords:
    """One access-checked source query and the fields it delivers to this user."""

    source: DataSourceDescriptor
    user: UserRepresentation
    relation: Subquery
    columns: list[tuple[FieldDef, ColumnElement]]

    def page(self, db: Session, rows: list, count: int) -> RecordsResponse:
        key = self.source.key
        actions = _actions_by_key(db, self.user, self.source, self.relation, [row[key] for row in rows])
        data = _records_data(db, self.source, self.columns, rows)
        return RecordsResponse(
            ITEMS=[RowResponse(key=str(row[key]), data=values, actions=actions[row[key]]) for row, values in zip(rows, data)],
            COUNT=count,
            model=_schema(self.source, self.columns, self.user.locale),
            projections=freshness(db, self.source.projections),
            data_model=self.source.model,
        )

    def csv(self, db: Session, rows: list) -> tuple[str, str]:
        fields = _schema(self.source, self.columns, self.user.locale).fields
        data = _records_data(db, self.source, self.columns, rows)
        return csv_text([field.label for field in fields], [[row[field.name] for field in fields] for row in data]), f"{self.source.name}.csv"


def query_records(user: UserRepresentation, source_name: str, params: dict) -> SourceRecords:
    source = data_source_registry.get(source_name)
    records = _records(user, source, params)
    return SourceRecords(source, user, records, _described_columns(source, records))


# The time buckets, each with the format of its name: 2026-03-02, 2026-W10, 2026-03, 2026.
# A week starts on Monday and belongs to the year that holds its Thursday.
_BUCKETS = {"day": "%Y-%m-%d", "week": "%x-W%v", "month": "%Y-%m", "year": "%Y"}
_MAX_GROUPS = 100


def _first_day(bucket: str, name: str) -> datetime.date:
    if bucket == "week":
        year, week = name.split("-W")
        return datetime.date.fromisocalendar(int(year), int(week), 1)
    return datetime.date.fromisoformat((name + "-01-01")[:10])


def _bucket_name(bucket: str, first_day: datetime.date) -> str:
    if bucket == "week":
        year, week, _ = first_day.isocalendar()
        return f"{year}-W{week:02d}"
    return first_day.isoformat()[: {"day": 10, "month": 7, "year": 4}[bucket]]


def _previous_first_day(bucket: str, first_day: datetime.date) -> datetime.date:
    if bucket == "year":
        return first_day.replace(year=first_day.year - 1)
    if bucket == "month":
        return (first_day - datetime.timedelta(days=1)).replace(day=1)
    return first_day - datetime.timedelta(days=7 if bucket == "week" else 1)


def _without_gaps(bucket: str, measured: dict[str, Any], empty: Any) -> list[tuple[str, Any]]:
    """The newest buckets in chronological order, including one extra to detect overflow."""
    if not measured:
        return []
    oldest, day = _first_day(bucket, min(measured)), _first_day(bucket, max(measured))
    buckets = []
    while len(buckets) <= _MAX_GROUPS:
        name = _bucket_name(bucket, day)
        buckets.append((name, measured.get(name, empty)))
        if day == oldest:
            break
        day = _previous_first_day(bucket, day)
    buckets.reverse()
    return buckets


def _holds(column: ColumnElement, shown: DisplayType, *kinds: DisplayType) -> bool:
    """Whether the column holds values of these kinds.

    How a field is declared to be shown does not change what the query delivers.
    Only an expression to which the query gives no type is taken as declared.
    """
    stored = shown if isinstance(column.type, sa.types.NullType) else display_type(column.type)
    return shown in kinds and stored in kinds


def aggregate_mistake(measure: str, field: str | None, group_by: str | None, bucket: str | None) -> tuple[str, str] | None:
    """The argument of an aggregate that fits no source, with what is wrong about it.

    A page that names an aggregate and a client that asks for one follow the same rules.
    """
    if measure not in typing.get_args(Measure):
        return "measure", "The measure is count, sum or avg."
    if measure == "count" and field is not None:
        return "field", "A count measures no field."
    if measure != "count" and field is None:
        return "field", f"'{measure}' needs the field to measure."
    if bucket is not None and group_by is None:
        return "bucket", "A bucket needs the field to group by."
    if bucket is not None and bucket not in typing.get_args(Bucket):
        return "bucket", f"The bucket is one of: {', '.join(typing.get_args(Bucket))}."
    return None


def aggregate(
    *,
    db: Session,
    user: UserRepresentation,
    source_name: str,
    params: dict,
    measure: str,
    field: str | None = None,
    group_by: str | None = None,
    bucket: str | None = None,
) -> AggregateResponse:
    """A count, sum or average over the records the source delivers to the user.

    ``measure`` is ``count``, ``sum`` or ``avg``; a sum or average names the
    ``field`` it measures. ``group_by`` gives one value per value of that field,
    the highest first. With ``bucket`` the field is a time, grouped by ``day``,
    ``week``, ``month`` or ``year``: every bucket from the first to the last one
    with records, in order of time. There are at most ``_MAX_GROUPS`` groups: the
    highest values, or the most recent buckets.
    """
    source = data_source_registry.get(source_name)
    records = _records(user, source, params)
    described = {field_def.name: (field_def, column) for field_def, column in _described_columns(source, records)}

    def refused(name: str, message: str) -> DataSourceParameterError:
        return DataSourceParameterError(source.name, [{"loc": (name,), "msg": message, "type": "value_error"}])

    def column_of(name: str, field_name: str) -> tuple[FieldDef, ColumnElement, DisplayType]:
        if field_name not in described:
            raise refused(name, f"The source delivers no field '{field_name}'.")
        field_def, column = described[field_name]
        return field_def, column, field_def.type or display_type(column.type)

    mistake = aggregate_mistake(measure, field, group_by, bucket)
    if mistake:
        raise refused(*mistake)
    if field is None:
        value, value_type, value_format = func.count(), "number", None
    else:
        measured, column, measured_type = column_of("field", field)
        if not _holds(column, measured_type, "number", "decimal"):
            raise refused("field", f"The field '{field}' holds no numbers.")
        # Nothing to add up is nothing, not unknown.
        value = func.coalesce(func.sum(column), 0) if measure == "sum" else func.avg(column)
        value_type, value_format = (measured_type if measure == "sum" else "decimal"), measured.format

    if group_by is None:
        total = db.scalar(select(value).select_from(records))
        return AggregateResponse(
            groups=[AggregateGroup(value=serialize_value(total))],
            value_type=value_type,
            value_format=value_format,
            projections=freshness(db, source.projections),
        )

    grouped, column, group_type = column_of("group_by", group_by)
    value = value.label("measured")
    if bucket is None:
        group = column.label("grouped")
        query = select(group, value).select_from(records).group_by(group).order_by(value.desc(), group.asc())
        groups = [(row.grouped, row.measured) for row in db.execute(query.limit(_MAX_GROUPS + 1))]
        shown = groups[:_MAX_GROUPS]
    elif not _holds(column, group_type, "date", "datetime"):
        raise refused("bucket", f"The field '{group_by}' holds no time.")
    else:
        if settings.time_zone != "UTC" and display_type(column.type) == "datetime":
            # Times are stored in UTC; the buckets are cut in the deployment's zone.
            column = func.convert_tz(column, "+00:00", settings.time_zone)
        group = func.date_format(column, _BUCKETS[bucket]).label("grouped")
        # A record without a time belongs to no bucket.
        query = select(group, value).select_from(records).where(column.is_not(None)).group_by(group).order_by(group.desc())
        measured = {row.grouped: row.measured for row in db.execute(query.limit(_MAX_GROUPS + 1))}
        # No records add up to nothing; their average is unknown.
        groups = _without_gaps(bucket, measured, None if measure == "avg" else 0)
        shown = groups[-_MAX_GROUPS:]

    return AggregateResponse(
        groups=[AggregateGroup(group=serialize_value(group), value=serialize_value(measured_value)) for group, measured_value in shown],
        more=len(groups) > _MAX_GROUPS,
        value_type=value_type,
        value_format=value_format,
        group_type=None if bucket else group_type,
        group_values=None if bucket else _value_labels(source, grouped, user.locale),
        projections=freshness(db, source.projections),
    )


def _one_record(db: Session, source: DataSourceDescriptor, records: Subquery, value: Any) -> Row | None:
    """The record with this key. A key names one record, so a source that delivers several under one key is defective."""
    found = db.execute(select(records).where(records.c[source.key] == value).limit(2)).all()
    if len(found) > 1:
        raise DataSourceResourceError(f"Data source '{source.name}': several records share one value of the key '{source.key}'.")
    return found[0] if found else None


def find_record(*, db: Session, user: UserRepresentation, source_name: str, params: dict, key: str) -> Row | None:
    """The record with this key, if the source delivers it to the user."""
    source = data_source_registry.get(source_name)
    records = _records(user, source, params)
    value = _key_value(records.c[source.key], key)
    return None if value is None else _one_record(db, source, records, value)


def _delivers_instance(db: Session, user: UserRepresentation, source: DataSourceDescriptor, params: dict, instance_id: uuid.UUID) -> bool:
    """Whether the source delivers this workflow instance to the user.

    Holds only for an instance of a declared workflow: the column the source
    names as ``instance_key`` may hold any id.
    """
    if source.instance_key is None:
        return False
    records = _records(user, source, params)
    instances = workflow_view_instances
    found = exists().where(
        records.c[source.instance_key] == instances.c.id,
        instances.c.id == instance_id,
        instances.c.workflow_name.in_(source.workflows),
    )
    return bool(db.scalar(select(found)))


def source_course(*, db: Session, user: UserRepresentation, source_name: str, params: dict, instance_id: uuid.UUID) -> InstanceCourse | None:
    source = data_source_registry.get(source_name)
    if not _delivers_instance(db, user, source, params, instance_id):
        return None
    steps = views.get_course_of_instance(db, instance_id, user.locale)
    forms = frozenset(step.task_id for step in steps if source.task_data and step.is_user_task and step.status == "completed")
    return InstanceCourse(steps, forms)


def _require_task_data(db: Session, user: UserRepresentation, source_name: str, params: dict, instance_id: uuid.UUID) -> None:
    source = data_source_registry.get(source_name)
    if not source.task_data or not _delivers_instance(db, user, source, params, instance_id):
        raise DataSourceRecordNotFoundError("The source does not deliver the task data of this instance")


def source_task_form(*, db: Session, user: UserRepresentation, source_name: str, params: dict, instance_id: uuid.UUID, task_id: uuid.UUID) -> CompletedForm:
    _require_task_data(db, user, source_name, params, instance_id)
    form = service_form.get_completed_form(db, instance_id, task_id, user.locale)
    if form is None:
        raise DataSourceRecordNotFoundError("The task has no completed form")
    return form


def source_task_file(*, db: Session, user: UserRepresentation, source_name: str, params: dict, instance_id: uuid.UUID, task_id: uuid.UUID, file_hash: str) -> FileContent:
    _require_task_data(db, user, source_name, params, instance_id)
    file = service_form.get_form_file(db, instance_id, task_id, file_hash)
    if file is None:
        raise DataSourceRecordNotFoundError("The form shows no such file")
    return file


def _delivered_record(db: Session, user: UserRepresentation, source_name: str, params: dict, key: str) -> tuple[DataSourceDescriptor, Subquery, Any]:
    """The source, its records and the key as the query compares it, if the source delivers that record of its data model to the user."""
    source = data_source_registry.get(source_name)
    if source.model is not None:
        records = _records(user, source, params)
        value = _key_value(records.c[source.key], key)
        if value is not None and db.scalar(select(exists().where(records.c[source.key] == value))):
            return source, records, value
    raise DataSourceRecordNotFoundError(f"Data source '{source_name}': no record '{key}' of a data model")


def record_versions(*, db: Session, user: UserRepresentation, source_name: str, params: dict, key: str) -> VersionChainResponse:
    """The versions of a record, oldest first, with the follow-up workflows the current one offers.

    The source delivers the records of a data model and must deliver this one
    to the user as it is now. A version shows the fields that the source
    declares, with the values its query delivers for that version, and
    the files of the declared file fields.
    """
    source, records, value = _delivered_record(db, user, source_name, params, key)
    columns = _described_columns(source, records)

    # Include the key so even a source with only file fields selects a column.
    names = dict.fromkeys([source.key, *(field.name for field, _ in columns)])
    fields = select(*(records.c[name] for name in names)).where(records.c[source.key] == value)
    versions = repository_data_model.version_rows(db, source.model_table(source.model), value, fields)
    files = repository_data_model.record_files(db, source.model, [(value, row.version) for row in versions], _file_fields(source))
    return VersionChainResponse(
        versions=[
            VersionEntry(data=_record_data(source, row.values, columns, row.version, files.get((value, row.version), {})), created_at=row.created_at, action=row.action)
            for row in versions
        ],
        model=_schema(source, columns, user.locale),
        actions=_actions_by_key(db, user, source, records, [value])[value],
    )


def load_record_file(*, db: Session, user: UserRepresentation, source_name: str, params: dict, key: str, version: int, file_hash: str) -> FileContent:
    """A file that a declared file field of one version of a record holds.

    The source must deliver the record to the user as it is now, like for its versions.
    """
    source, _, value = _delivered_record(db, user, source_name, params, key)
    file = repository_data_model.record_file(db, source.model, value, version, file_hash, _file_fields(source))
    if file is None:
        raise DataSourceRecordNotFoundError(f"Data source '{source_name}': the record '{key}' shows no such file")
    return file


def record_action(*, db: Session, user: UserRepresentation, source_name: str, params: dict, key: str, action_key: str) -> tuple[str, dict]:
    """Resolve the workflow and server-built seed offered for this user and record."""
    source = data_source_registry.get(source_name)
    records = _records(user, source, params)
    action = next((action for action in source.actions if action.key == action_key), None)
    value = _key_value(records.c[source.key], key)
    record = _one_record(db, source, records, value) if action is not None and value is not None else None
    if record is None or db.execute(_offering(db, user, source, records, action, [value])).first() is None:
        raise DataSourceRecordNotFoundError(f"Data source '{source_name}': no record '{key}' that offers '{action_key}'")

    payload = action.payload(record) if action.payload else {"source_id": str(value)}
    return action.target, payload
