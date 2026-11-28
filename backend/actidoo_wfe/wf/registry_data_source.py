# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Register the records, fields and actions a data source offers."""

from __future__ import annotations

import inspect
import re
import typing
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property

import pydantic
from sqlalchemy import ColumnElement, Select, Subquery, Table, false, select

from actidoo_wfe.i18n import is_catalog_registered, translate_label
from actidoo_wfe.wf.exceptions import DataModelNotFoundError, DataSourceNotFoundError, DataSourceResourceError
from actidoo_wfe.wf.models import DataProjectionState, WorkflowManagedMixin
from actidoo_wfe.wf.read_views import participant_instance_ids, workflow_view_instances, workflow_view_user_tasks
from actidoo_wfe.wf.registry_data_model import data_model_registry
from actidoo_wfe.wf.service_projections import projection_registry
from actidoo_wfe.wf.types import UserRepresentation
from actidoo_wfe.wf.types_data_source import DisplayType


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
    # (query, db, user) -> query
    row_filter: Callable | None = None
    # (record) -> dict
    payload: Callable | None = None


def requires_role(*roles: str) -> Callable:
    """A row filter that keeps every row if the user has one of the roles, and none otherwise.

    Chain a ``.where(...)`` after it for "the role and a condition of the record".
    """

    def _filter(query, db, user):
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
        return self._limited(view, "workflow_instances_of_user", view.c.id.in_(participant_instance_ids(user)))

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
        of_projection = select(state.workflow_instance_id, state.status, state.processed_revision, state.processed_at).where(state.projection == name)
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
):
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

    def decorator(query: Callable) -> Callable:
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

        data_source_registry.register(descriptor)
        return query

    return decorator
