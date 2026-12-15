# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Register navigation areas and pages, and build the blocks of a page for its reader."""

from __future__ import annotations

import datetime
import logging
import re
import sys
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal, TypeVar, get_args

from sqlalchemy.orm import Session

from actidoo_wfe.i18n import is_catalog_registered, translate_label
from actidoo_wfe.venusian_scan import register_on_scan
from actidoo_wfe.wf.exceptions import DataSourceNotFoundError, PageDefinitionError, PageNotFoundError
from actidoo_wfe.wf.service_data_sources import aggregate_mistake, data_source_registry, find_record, source_course
from actidoo_wfe.wf.service_workflow import can_load_workflow, get_allowed_workflow_names_to_start, get_workflow_title_cached
from actidoo_wfe.wf.types import (
    Block,
    Bucket,
    ChartBlock,
    ChartKind,
    CheckboxBlock,
    ColumnsBlock,
    CurrentRecordBlock,
    DateBlock,
    ExpanderBlock,
    HeadingBlock,
    InstanceCourse,
    KeyFigureBlock,
    Measure,
    ParagraphBlock,
    SelectBlock,
    SelectOption,
    StartWorkflowBlock,
    TableBlock,
    TabsBlock,
    TaskFormBlock,
    TaskFormReference,
    TextBlock,
    TimelineBlock,
    TimelineItem,
    UserRepresentation,
)

log = logging.getLogger(__name__)

_NAME = re.compile(r"[a-z][a-z0-9_]*")


# eq=False: a descriptor is compared and hashed by identity.
@dataclass(frozen=True, eq=False)
class PageDescriptor:
    name: str
    render: Callable[[Page], None]
    roles: tuple[str, ...]
    sources: tuple[str, ...]
    title: str | None
    catalog: str | None

    def require_source(self, name: str) -> None:
        if name not in self.sources:
            raise PageNotFoundError(f"Page '{self.name}' does not declare the data source '{name}'")


class PageRegistry:
    def __init__(self) -> None:
        self._pages: dict[str, PageDescriptor] = {}

    def register(self, descriptor: PageDescriptor) -> None:
        existing = self._pages.setdefault(descriptor.name, descriptor)
        if existing.render is not descriptor.render:
            raise ValueError(f"Page '{descriptor.name}' is already registered with another function ({existing.render.__module__}.{existing.render.__qualname__})")

    def get(self, name: str) -> PageDescriptor:
        try:
            return self._pages[name]
        except KeyError:
            raise PageNotFoundError(f"Page '{name}' is not registered") from None

    def all(self) -> list[PageDescriptor]:
        return list(self._pages.values())

    def clear(self) -> None:
        self._pages.clear()


page_registry = PageRegistry()

# A decorated function stays what it is, with its signature.
_PageFunction = TypeVar("_PageFunction", bound=Callable[["Page"], None])


def register_page(
    *,
    name: str,
    roles: list[str],
    sources: list[str] | None = None,
    title: str | None = None,
    catalog: str | None = None,
) -> Callable[[_PageFunction], _PageFunction]:
    """Decorator that registers a function as a page.

    Usage::

        @register_page(name="open_orders", title="Open orders", roles=["sales"], sources=["open_orders"])
        def open_orders(page):
            status = page.select("status", label="Status", options=[("", "All"), ("running", "Running")])
            selected = page.table("orders", source="open_orders", params={"status": status or None}, selectable=True)
            course(page, selected)

    The function describes the page by calling blocks on ``page``. It runs again
    whenever an input changes. ``roles`` name who may open the page: a user needs
    one of them. ``sources`` name the data sources the page uses; all data on the
    page comes from them. ``title`` and the labels on the page are translated with
    ``catalog`` (``actidoo_wfe.i18n.register_catalog``).
    """
    if not _NAME.fullmatch(name):
        raise ValueError(f"Page '{name}': the name starts with a lowercase letter and holds lowercase letters, digits and underscores only.")
    if not roles:
        raise ValueError(f"Page '{name}': name the roles that may open the page.")

    def decorator(render: _PageFunction) -> _PageFunction:
        descriptor = PageDescriptor(name=name, render=render, roles=tuple(roles), sources=tuple(sources or []), title=title, catalog=catalog)
        register_on_scan(lambda: page_registry.register(descriptor), render)
        return render

    return decorator


EntryKind = Literal["page", "workflow_start"]


@dataclass(frozen=True)
class AreaEntry:
    kind: EntryKind
    # The name of the page or the workflow.
    target: str
    # Shown instead of the target's own title.
    label: str | None = None
    # The catalog of the declaration the entry comes from, which translates the label. Set when the declarations are merged.
    catalog: str | None = field(default=None, compare=False)


def page_entry(name: str, *, label: str | None = None) -> AreaEntry:
    """An entry that opens a registered page."""
    return AreaEntry("page", name, label)


def workflow_start_entry(name: str, *, label: str | None = None) -> AreaEntry:
    """An entry that starts a workflow."""
    return AreaEntry("workflow_start", name, label)


@dataclass(frozen=True)
class AreaDeclaration:
    """What one call of ``register_area`` says about an area."""

    id: str
    label: str | None
    catalog: str | None
    order: int | None
    entries: tuple[AreaEntry, ...]
    # The module that made the declaration.
    module: str


@dataclass(frozen=True)
class Area:
    """An area as the menu shows it: every declaration of its id, merged."""

    id: str
    label: str | None
    catalog: str | None
    order: int | None
    entries: tuple[AreaEntry, ...]


class AreaRegistry:
    def __init__(self) -> None:
        self._declarations: list[AreaDeclaration] = []

    def register(self, declaration: AreaDeclaration) -> None:
        # A module that is imported again says the same thing twice.
        if declaration not in self._declarations:
            self._declarations.append(declaration)

    def declarations(self) -> list[AreaDeclaration]:
        return list(self._declarations)

    def areas(self) -> list[Area]:
        """The areas, each merged from the declarations of its id.

        Entries add up, and each keeps the catalog of its declaration. Where
        declarations disagree about label, catalog or order, the one from the
        module that sorts first wins, so the result does not depend on the order
        of imports.
        """
        by_id: dict[str, list[AreaDeclaration]] = {}
        for declaration in sorted(self._declarations, key=lambda declaration: declaration.module):
            by_id.setdefault(declaration.id, []).append(declaration)

        areas: list[Area] = []
        for area_id, declarations in by_id.items():
            named = next((declaration for declaration in declarations if declaration.label is not None), None)
            ordered = next((declaration for declaration in declarations if declaration.order is not None), None)
            areas.append(
                Area(
                    id=area_id,
                    label=named.label if named else None,
                    # The label is translated with the catalog of the declaration it comes from.
                    catalog=named.catalog if named else next((declaration.catalog for declaration in declarations if declaration.catalog), None),
                    order=ordered.order if ordered else None,
                    entries=tuple(dict.fromkeys(replace(entry, catalog=declaration.catalog) for declaration in declarations for entry in declaration.entries)),
                ),
            )
        return areas

    def disagreements(self) -> list[str]:
        """A warning for every area whose declarations name different labels or orders."""
        warnings: list[str] = []
        for area in self.areas():
            declarations = sorted((declaration for declaration in self._declarations if declaration.id == area.id), key=lambda declaration: declaration.module)
            for what in ("label", "order"):
                stated = [declaration for declaration in declarations if getattr(declaration, what) is not None]
                differing = [declaration for declaration in stated[1:] if getattr(declaration, what) != getattr(stated[0], what)]
                for declaration in differing:
                    warnings.append(
                        f"Area '{area.id}': {declaration.module} declares the {what} {getattr(declaration, what)!r}, "
                        f"{stated[0].module} declares {getattr(stated[0], what)!r}. Using the one of {stated[0].module}.",
                    )
        return warnings

    def clear(self) -> None:
        self._declarations.clear()


area_registry = AreaRegistry()


def register_area(
    id: str,
    *,
    label: str | None = None,
    catalog: str | None = None,
    order: int | None = None,
    entries: list[AreaEntry] | None = None,
) -> None:
    """Declare an area of the menu, or add entries to one.

    Usage::

        register_area(
            "sales",
            label="Sales",
            order=10,
            entries=[page_entry("open_orders"), workflow_start_entry("OrderApproval")],
        )

    Declarations with the same ``id`` are merged: their entries add up. An
    extension that only adds entries to the area of another leaves ``label`` and
    ``order`` out. ``label`` and the labels of entries are translated with
    ``catalog`` (``actidoo_wfe.i18n.register_catalog``). Areas with a lower
    ``order`` come first.

    A user sees an entry only if they may use what it leads to, and an area only
    if it has an entry for them.
    """
    if not _NAME.fullmatch(id):
        raise ValueError(f"Area '{id}': the id starts with a lowercase letter and holds lowercase letters, digits and underscores only.")
    declaration = AreaDeclaration(
        id=id,
        label=label,
        catalog=catalog,
        order=order,
        entries=tuple(entries or []),
        module=sys._getframe(1).f_globals["__name__"],
    )
    register_on_scan(lambda: area_registry.register(declaration))


_MAX_PAGE_SIZE = 200


class Column:
    """A place for blocks: those called inside ``with`` go into it. A column of ``page.columns``, or the section of ``page.expander``."""

    def __init__(self, page: Page, blocks: list[Block]) -> None:
        self._page = page
        self._blocks = blocks

    def __enter__(self) -> None:
        self._page._open.append(self._blocks)

    def __exit__(self, *exc_info) -> None:
        self._page._open.pop()


@dataclass(frozen=True)
class Selection:
    """The record the user selected in a table, with the source and the parameters that deliver it.

    ``key`` is the key of the record. ``instance_id`` is the workflow instance
    the record belongs to, for a source that names an ``instance_key``.
    """

    source: str
    params: dict
    key: str
    instance_id: uuid.UUID | None = None


class Page:
    """What a page function works with: who asks, and the blocks to call.

    An input returns its current value, a table its selected record. Both come
    from the address of the page, so the function runs again with every change
    and keeps no state of its own.
    """

    def __init__(self, *, descriptor: PageDescriptor, user: UserRepresentation, db: Session, values: Mapping[str, str]) -> None:
        self.user = user
        self.locale = user.locale
        self.blocks: list[Block] = []
        # Where a block goes: the page, or the column that is open.
        self._open: list[list[Block]] = [self.blocks]
        self._descriptor = descriptor
        self._db = db
        self._values = values
        self._keys: set[str] = set()

    def select(self, key: str, *, label: str, options: Sequence[tuple[str, str] | str], default: str | None = None) -> str:
        """An input with a fixed set of options; returns the value of the chosen one.

        An option is a ``(value, label)`` pair, or a value that is its own label.
        While the user has not chosen, ``default`` applies, else the first option.
        """
        choices, value = self._choice(key, options, default)
        self._add(SelectBlock(key=key, label=self._label(label), options=choices, value=value))
        return value

    def tabs(self, key: str, *, options: Sequence[tuple[str, str] | str], default: str | None = None) -> str:
        """A row of tabs; returns the value of the selected one.

        The options are given as for ``select``. The function then calls the
        blocks of that tab, so the content of the other tabs is never built.
        """
        choices, value = self._choice(key, options, default)
        self._add(TabsBlock(key=key, options=choices, value=value))
        return value

    def text(self, key: str, *, label: str, default: str = "", max_length: int = 200) -> str:
        """An input for a line of text; returns what the user entered.

        While the user has entered nothing, ``default`` applies. A text longer
        than ``max_length`` counts as not entered.
        """
        self._claim(key)
        value = self._values.get(key)
        if value is None or len(value) > max_length:
            value = default
        self._add(TextBlock(key=key, label=self._label(label), value=value, max_length=max_length))
        return value

    def date(self, key: str, *, label: str, default: datetime.date | None = None) -> datetime.date | None:
        """An input for a day; returns the day the user chose, if any.

        While the user has chosen none, ``default`` applies. What is no day
        counts as not chosen.
        """
        self._claim(key)
        value = default
        entered = self._values.get(key)
        if entered is not None:
            try:
                value = datetime.date.fromisoformat(entered) if entered else None
            except ValueError:
                value = default
        self._add(DateBlock(key=key, label=self._label(label), value=value))
        return value

    def checkbox(self, key: str, *, label: str, default: bool = False) -> bool:
        """An input that is on or off; returns whether it is on.

        While the user has not chosen, ``default`` applies.
        """
        self._claim(key)
        value = {"true": True, "false": False}.get(self._values.get(key), default)
        self._add(CheckboxBlock(key=key, label=self._label(label), value=value))
        return value

    def table(
        self,
        key: str,
        *,
        source: str,
        params: dict | None = None,
        columns: Sequence[str] | None = None,
        selectable: bool = False,
        selection_view: Literal["inline", "detail"] = "inline",
        search: bool = True,
        page_size: int = 20,
        sort: str | None = None,
        title: str | None = None,
        export: bool = False,
    ) -> Selection | None:
        """A table of the records of a data source, with paging, sorting and search.

        The table stands under the label of its source. ``title`` replaces the
        label, and an empty title leaves it out.

        ``columns`` name the fields to show; without them the table shows every
        field of the source. ``sort`` is the order while the user has not chosen
        one, such as ``"created_at.desc"``. With ``selectable`` the user can pick
        a record, and the table returns it as a ``Selection`` - only if the
        source delivers that record to this user. The selected row stays in the
        table; with ``selection_view="detail"`` it replaces the table, with a
        link back to the list. With ``export`` the user can download the
        records as CSV: all of them that match the search and the filters, with
        every field of the source.
        """
        self._claim(key)
        block = f"table '{key}'"
        params = dict(params or {})
        self._require_source(block, source, params, fields=columns or ())
        if not 1 <= page_size <= _MAX_PAGE_SIZE:
            raise PageDefinitionError(f"Page '{self._descriptor.name}': {block} needs a page size between 1 and {_MAX_PAGE_SIZE}.")
        if selection_view not in ("inline", "detail") or (selection_view == "detail" and not selectable):
            raise PageDefinitionError(f"Page '{self._descriptor.name}': {block} shows a selection 'inline' or as 'detail', and only if it is selectable.")
        if sort is not None:
            field, _, direction = sort.rpartition(".")
            if direction not in ("asc", "desc"):
                raise PageDefinitionError(f"Page '{self._descriptor.name}': {block} sorts by a field and a direction, such as 'created_at.desc', not by '{sort}'.")
            self._require_source(block, source, params, values=[field])
        descriptor = data_source_registry.get(source)
        if title is None:
            title = descriptor.translated_label(self.locale)
        elif title:
            title = self._label(title)
        selection = None
        chosen = self._values.get(key) if selectable else None
        record = find_record(db=self._db, user=self.user, source_name=source, params=params, key=chosen) if chosen else None
        if record is not None:
            instance = record._mapping[descriptor.instance_key] if descriptor.instance_key else None
            selection = Selection(source=source, params=dict(params), key=str(record._mapping[descriptor.key]), instance_id=_uuid(instance))
        self._add(
            TableBlock(
                key=key,
                title=title or None,
                source=source,
                params=params,
                columns=list(columns) if columns is not None else None,
                selectable="detail" if selectable and selection_view == "detail" else selectable,
                search=search,
                page_size=page_size,
                sort=sort,
                selected=selection.key if selection else None,
                export=export,
            ),
        )
        return selection

    def current_record(self, selection: Selection, *, fields: Sequence[str] | None = None) -> None:
        """The selected record of a data model as it is now: its fields, its files and the actions it offers.

        ``fields`` name the fields to show; without them every field of the source.
        """
        self._require_source("current_record", selection.source, selection.params, fields=fields or ())
        if data_source_registry.get(selection.source).model is None:
            raise PageDefinitionError(f"Page '{self._descriptor.name}': current_record requires a model-backed source.")
        self._add(CurrentRecordBlock(source=selection.source, record=selection.key, params=dict(selection.params), fields=list(fields) if fields is not None else None))

    def key_figure(self, *, label: str, source: str, params: dict | None = None, measure: Measure = "count", field: str | None = None) -> None:
        """One number over the records of a data source.

        ``measure`` is ``count`` for the number of records, or ``sum`` or ``avg``
        of the declared field ``field``. The number is shown as that field is,
        for example as an amount of money.
        """
        params = dict(params or {})
        block = f"key figure '{label}'"
        self._require_source(block, source, params, values=[field] if field else ())
        self._require_aggregate(block, measure, field)
        self._add(KeyFigureBlock(label=self._label(label), source=source, params=params, measure=measure, field=field))

    def chart(
        self,
        *,
        source: str,
        group_by: str,
        bucket: Bucket | None = None,
        kind: ChartKind = "bar",
        params: dict | None = None,
        measure: Measure = "count",
        field: str | None = None,
        title: str | None = None,
    ) -> None:
        """A chart with one value per group of records of a data source.

        ``group_by`` names the declared field whose values form the groups. With
        ``bucket`` that field is a time and the groups are days, weeks, months or
        years (``day``, ``week``, ``month``, ``year``). ``measure`` and ``field``
        are as for ``key_figure``. ``kind`` is ``bar``, or ``line`` for a line
        through spans of time.
        """
        params = dict(params or {})
        block = f"chart '{title}'" if title else "a chart"
        self._require_source(block, source, params, values=[group_by, *([field] if field else ())])
        self._require_aggregate(block, measure, field, group_by, bucket)
        if kind not in get_args(ChartKind):
            raise PageDefinitionError(f"Page '{self._descriptor.name}': a chart is a 'bar' or a 'line'.")
        if kind == "line" and bucket is None:
            raise PageDefinitionError(f"Page '{self._descriptor.name}': a line needs a bucket; the values of a field have no order to draw a line through.")
        self._add(
            ChartBlock(
                title=self._label(title) if title else None,
                kind=kind,
                source=source,
                params=params,
                measure=measure,
                field=field,
                group_by=group_by,
                bucket=bucket,
            ),
        )

    def heading(self, text: str) -> None:
        """A heading above the blocks that follow."""
        self._add(HeadingBlock(text=self._label(text)))

    def paragraph(self, text: str) -> None:
        """A text for the reader, such as a hint or an explanation. It is shown as plain text."""
        self._add(ParagraphBlock(text=self._label(text)))

    def expander(self, label: str, *, expanded: bool = False) -> Column:
        """A section the user opens and closes. The blocks called inside ``with`` go into it::

            with page.expander("More filters"):
                since = page.date("since", label="Started since")

        It is closed at first unless ``expanded`` is set. The function calls the
        blocks of the section either way, so an input inside it keeps its value
        while the section is closed.
        """
        block = ExpanderBlock(label=self._label(label), expanded=expanded, blocks=[])
        self._add(block)
        return Column(self, block.blocks)

    def columns(self, *widths: int) -> tuple[Column, ...]:
        """Blocks side by side; returns the columns from left to right.

        Each argument is a column and says how wide it is against the others:
        ``page.columns(2, 1)`` gives the first column two thirds of the width.
        Without arguments there are two columns of the same width. A block goes
        into a column while that column is open::

            table, detail = page.columns(2, 1)
            with table:
                selected = page.table("claims", source="claims", selectable=True)
            with detail:
                course(page, selected)

        Where the window is too narrow for them, the columns follow one another.
        """
        widths = widths or (1, 1)
        if len(widths) < 2 or any(width < 1 for width in widths):
            raise PageDefinitionError(f"Page '{self._descriptor.name}': columns come at least in twos, each with a share of the width from 1.")
        block = ColumnsBlock(columns=[[] for _ in widths], widths=list(widths))
        self._add(block)
        return tuple(Column(self, blocks) for blocks in block.columns)

    def timeline(self, items: Sequence[TimelineItem], *, title: str | None = None, empty: str | None = None) -> None:
        """A list of things that happened, in the given order. ``empty`` stands in their place while there are none."""
        self._add(TimelineBlock(title=self._label(title) if title else None, items=list(items), empty=self._label(empty) if empty else None))

    def task_form(self, selection: Selection | None, *, task: str | uuid.UUID | None, title: str | None = None) -> None:
        """The form of a completed user task, as it was submitted, for reading only.

        ``task`` is the id of a user task of the workflow instance of the selected
        record. Nothing is shown unless the source of the selection grants access
        to task data and the task is a completed user task of that instance.
        """
        form = _form_reference(selection, self._course(selection), _uuid(task))
        if form:
            self._add(TaskFormBlock(title=self._label(title) if title else None, form=form))

    def submitted_forms(self, selection: Selection | None, *, title: str | None = None) -> None:
        """The forms submitted for the workflow instance of the selected record, in the order of its tasks.

        Nothing is shown unless the source of the selection grants access to task data.
        """
        instance_course = self._course(selection)
        for step in instance_course.steps if instance_course else ():
            form = _form_reference(selection, instance_course, step.task_id)
            if form:
                self._add(TaskFormBlock(title=self._label(title) if title else step.title, form=form))

    def start_workflow(self, workflow: str, *, label: str | None = None) -> None:
        """A button that starts a workflow and opens its first task.

        Shown only if the user may start the workflow. Without ``label`` the
        button carries the title of the workflow.
        """
        if workflow not in get_allowed_workflow_names_to_start(self.user):
            return
        self._add(StartWorkflowBlock(workflow=workflow, label=self._label(label) if label else get_workflow_title_cached(workflow, self.locale)))

    def _course(self, selection: Selection | None) -> InstanceCourse | None:
        """The course of the workflow instance of the selected record, if it has one."""
        if selection is None:
            return None
        self._require_source("the selection", selection.source, selection.params)
        if data_source_registry.get(selection.source).instance_key is None:
            raise PageDefinitionError(f"Page '{self._descriptor.name}': the data source '{selection.source}' names no instance_key, so its records have no workflow instance.")
        if selection.instance_id is None:
            return None
        return source_course(db=self._db, user=self.user, source_name=selection.source, params=selection.params, instance_id=selection.instance_id)

    def _add(self, block: Block) -> None:
        self._open[-1].append(block)

    def _choice(self, key: str, options: Sequence[tuple[str, str] | str], default: str | None) -> tuple[list[SelectOption], str]:
        """The options of an input that offers a fixed set, and the value of the one in effect."""
        self._claim(key)
        pairs = [(option, option) if isinstance(option, str) else option for option in options]
        values = [value for value, _ in pairs]
        if not values or (default is not None and default not in values):
            raise PageDefinitionError(f"Page '{self._descriptor.name}': '{key}' needs options, and its default must be one of them.")
        value = self._values.get(key)
        if value not in values:
            value = default if default is not None else values[0]
        return [SelectOption(value=option_value, label=self._label(option_label)) for option_value, option_label in pairs], value

    def _require_aggregate(self, block: str, measure: str, field: str | None, group_by: str | None = None, bucket: str | None = None) -> None:
        mistake = aggregate_mistake(measure, field, group_by, bucket)
        if mistake:
            raise PageDefinitionError(f"Page '{self._descriptor.name}': {block}: {mistake[1]}")

    def _label(self, label: str) -> str:
        return translate_label(label, self._descriptor.catalog, self.locale)

    def _claim(self, key: str) -> None:
        """Keys carry the state of a block in the address of the page, so each is used once."""
        if not _NAME.fullmatch(key):
            raise PageDefinitionError(f"Page '{self._descriptor.name}': the key '{key}' must start with a lowercase letter and hold lowercase letters, digits and underscores only.")
        if key in self._keys:
            raise PageDefinitionError(f"Page '{self._descriptor.name}': the key '{key}' is used twice.")
        self._keys.add(key)

    def _require_source(self, block: str, source: str, params: dict, *, fields: Iterable[str] = (), values: Iterable[str] = ()) -> None:
        """The page declares the source, and the source knows what the block names.

        ``fields`` are shown, ``values`` are sorted, grouped or measured by, which a file cannot be.
        """
        page = self._descriptor.name
        if source not in self._descriptor.sources:
            raise PageDefinitionError(f"Page '{page}' does not declare the data source '{source}'.")
        descriptor = data_source_registry.get(source)
        for name in params:
            if name not in descriptor.parameters.model_fields:
                raise PageDefinitionError(f"Page '{page}': {block} passes '{name}', which is no parameter of the data source '{source}'.")
        declared = {field.name: field.type for field in descriptor.fields}
        values = list(values)
        for name in [*fields, *values]:
            if name not in declared:
                raise PageDefinitionError(f"Page '{page}': {block} names '{name}', which is no field of the data source '{source}'.")
        for name in values:
            if declared[name] == "file":
                raise PageDefinitionError(f"Page '{page}': {block} cannot sort, group or measure by the file field '{name}' of the data source '{source}'.")


def _uuid(value: str | uuid.UUID | None) -> uuid.UUID | None:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(value)
    except (TypeError, ValueError):
        return None


def _form_reference(selection: Selection | None, course: InstanceCourse | None, task_id: uuid.UUID | None) -> TaskFormReference | None:
    """Where the client fetches the form of a task, if the course offers it: a completed user task of a source that grants access to task data."""
    if selection is None or course is None or task_id not in course.form_tasks:
        return None
    return TaskFormReference(source=selection.source, params=selection.params, instance=str(selection.instance_id), task=str(task_id))


def record_overview(page: Page, *, source: str, key: str = "records", columns: Sequence[str] | None = None) -> None:
    """The standard overview of the records of a data model: a table with search and export.

    ``source`` is a data source that delivers the records of a data model
    (``model=...``). A record opens with its versions and files. ``columns``
    name the fields the table shows; the opened record and the export show every
    field of the source.
    """
    page._require_source("record_overview", source, {})
    if data_source_registry.get(source).model is None:
        raise PageDefinitionError(f"Page '{page._descriptor.name}': record_overview needs a data source that delivers the records of a data model, and '{source}' names none.")
    page.table(key, source=source, columns=columns, title="", export=True)


def course(page: Page, selection: Selection | None, *, title: str | None = None, empty: str | None = None) -> None:
    """Shows the course of the workflow instance of a selected record: the user tasks it reached, who worked on each and when.

    ``selection`` is what a selectable table returned. Its source names the
    workflow instance of a record with ``instance_key``. While no record is
    selected, or the record has no instance, nothing is shown; with ``empty``
    that text is shown instead.
    Where the source grants access to task data, a completed user task opens as
    a read-only form.
    """
    instance_course = page._course(selection)
    if instance_course is None:
        if empty:
            page.timeline([], title=title, empty=empty)
        return
    items = []
    for step in instance_course.steps:
        principal = step.completed_by_user_name or step.assigned_user_name
        # A delegate who completed the task, or took the open one over, is the one who worked on it.
        delegate = step.completed_by_delegate_user_name if step.status == "completed" else step.assigned_delegate_user_name
        items.append(
            TimelineItem(
                title=step.title,
                subtitle=step.lane,
                person=delegate or principal,
                on_behalf_of=principal if delegate else None,
                state=step.status,
                at=step.ready_at,
                until=step.completed_at,
                form=_form_reference(selection, instance_course, step.task_id),
            )
        )
    page.timeline(items, title=title)


def validate_pages() -> list[str]:
    """An error for every page or area that names something unknown. Run once everything is registered."""
    errors: list[str] = []
    for page in page_registry.all():
        for source in page.sources:
            try:
                data_source_registry.get(source)
            except DataSourceNotFoundError:
                errors.append(f"Page '{page.name}' names the unknown data source '{source}'.")
        if page.catalog is not None and not is_catalog_registered(page.catalog):
            errors.append(f"Page '{page.name}' names the unknown catalog '{page.catalog}'.")

    known_pages = {page.name for page in page_registry.all()}
    for declaration in area_registry.declarations():
        for entry in declaration.entries:
            if entry.kind == "page":
                known = entry.target in known_pages
            elif entry.kind == "workflow_start":
                known = can_load_workflow(entry.target)
            else:
                errors.append(f"Area '{declaration.id}' ({declaration.module}) has an entry of the unknown kind '{entry.kind}'.")
                continue
            if not known:
                errors.append(f"Area '{declaration.id}' ({declaration.module}) has an entry for the unknown {entry.kind.replace('_', ' ')} '{entry.target}'.")
        if declaration.catalog is not None and not is_catalog_registered(declaration.catalog):
            errors.append(f"Area '{declaration.id}' ({declaration.module}) names the unknown catalog '{declaration.catalog}'.")
    return errors
