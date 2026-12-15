# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Register projections and maintain their derived rows from stored workflow state."""

from __future__ import annotations

import datetime
import logging
import re
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from typing import Any, TypeVar

from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from actidoo_wfe.database import is_lock_unavailable
from actidoo_wfe.venusian_scan import register_on_scan
from actidoo_wfe.wf import events, repository_projection
from actidoo_wfe.wf.exceptions import ProjectionNotFoundError, WorkflowInstanceBusyException
from actidoo_wfe.wf.types import ProjectionDescriptor, ProjectionStatus, WorkflowInstanceState
from actidoo_wfe.wf.views import following_instance_ids, load_instance_state

log = logging.getLogger(__name__)

# How long one sweep works before it gives way to the next.
SWEEP_SECONDS = 20
# The updates a sweep takes of one projection before it turns to the next.
PORTION = 100
# A rebuild asks for no further instances while this many updates of its projection are waiting.
REBUILD_BACKLOG = 200
# The attempts an update gets before it waits for an operator or a new change of its instance.
MAX_ATTEMPTS = 3
_RETRY_AFTER = (datetime.timedelta(minutes=1), datetime.timedelta(minutes=10))

_NAME = re.compile(r"[a-z][a-z0-9_]*")


class ProjectionRegistry:
    def __init__(self) -> None:
        self._projections: dict[str, ProjectionDescriptor] = {}

    def register(self, descriptor: ProjectionDescriptor) -> None:
        existing = self._projections.get(descriptor.name)
        if existing is not None:
            if existing.project is not descriptor.project:
                raise ValueError(f"Projection '{descriptor.name}' is already registered with another function ({existing.project.__module__}.{existing.project.__qualname__})")
            return
        for other in self._projections.values():
            shared = [table.__name__ for table in descriptor.tables if table in other.tables]
            if shared:
                # Publishing replaces the rows of an instance, so two projections would delete each other's.
                raise ValueError(f"Projection '{descriptor.name}': {', '.join(shared)} already belongs to the projection '{other.name}'.")
        self._projections[descriptor.name] = descriptor

    def get(self, name: str) -> ProjectionDescriptor:
        try:
            return self._projections[name]
        except KeyError:
            raise ProjectionNotFoundError(name, sorted(self._projections)) from None

    def all(self) -> list[ProjectionDescriptor]:
        return list(self._projections.values())

    def of_workflow(self, workflow_name: str) -> list[ProjectionDescriptor]:
        return [projection for projection in self._projections.values() if projection.workflow == workflow_name]

    def validate(self, *, workflow_exists: Callable[[str], bool]) -> list[str]:
        """An error for every projection of a workflow that does not exist. Run once every workflow is known."""
        return [f"Projection '{projection.name}' names the unknown workflow '{projection.workflow}'." for projection in self._projections.values() if not workflow_exists(projection.workflow)]

    def clear(self) -> None:
        self._projections.clear()


projection_registry = ProjectionRegistry()


def create_registered_projection_tables(engine) -> None:
    """Create the tables of all registered projections (idempotent).

    Dev/test only: the bundled demo projection has no Alembic migration. Real
    extensions ship migrations for their tables. Callers must gate this on
    ``settings.show_test_workflows`` so it never runs in production.
    """
    for projection in projection_registry.all():
        for model in projection.tables:
            model.__table__.create(bind=engine, checkfirst=True)


def _check_table(name: str, model: type) -> None:
    """A table of a projection holds rows per workflow instance and loses them with the instance."""
    table = getattr(model, "__table__", None)
    if table is None:
        raise ValueError(f"Projection '{name}': {model!r} is no mapped table.")
    if [column.name for column in table.primary_key.columns] != ["workflow_instance_id", "row_key"]:
        raise ValueError(f"Projection '{name}': the primary key of '{table.name}' must be (workflow_instance_id, row_key). Use ProjectionMixin.")
    cascades = any(key.target_fullname == "workflow_instances.id" and key.ondelete == "CASCADE" for key in table.c.workflow_instance_id.foreign_keys)
    if not cascades:
        raise ValueError(f"Projection '{name}': '{table.name}.workflow_instance_id' must reference workflow_instances.id with ON DELETE CASCADE. Use ProjectionMixin.")


# A decorated function stays what it is, with its signature.
_ProjectionFunction = TypeVar("_ProjectionFunction", bound=Callable[[WorkflowInstanceState], Iterable[Any]])


def register_projection(*, name: str, workflow: str, revision: int, tables: Sequence[type]) -> Callable[[_ProjectionFunction], _ProjectionFunction]:
    """Register a function that derives rows from the stored state of a workflow instance.

    The function receives the state of one instance of ``workflow`` and returns
    the rows that describe it: instances of the classes in ``tables``, each with
    a ``row_key``. The engine keeps the tables up to date in the background::

        @register_projection(name="expense_facts", workflow="ExpenseApproval", revision=1, tables=[ExpenseFact])
        def expense_facts(state: WorkflowInstanceState) -> list[ExpenseFact]:
            return [ExpenseFact(row_key="expense", amount=state.data.get("amount"), status=state.status)]

    The function is pure: it reads nothing but the state it is given. Raise
    ``revision`` whenever it derives something else than before; the engine then
    builds the rows of every instance anew.
    """
    if not _NAME.fullmatch(name):
        raise ValueError(f"Projection '{name}': the name must start with a lowercase letter and hold lowercase letters, digits and underscores only.")
    if not isinstance(revision, int) or revision < 1:
        raise ValueError(f"Projection '{name}': the revision is a whole number from 1.")
    if not tables:
        raise ValueError(f"Projection '{name}' must name the tables it writes.")
    for model in tables:
        _check_table(name, model)

    def decorator(function: _ProjectionFunction) -> _ProjectionFunction:
        descriptor = ProjectionDescriptor(name=name, workflow=workflow, revision=revision, tables=tuple(tables), project=function)
        register_on_scan(lambda: projection_registry.register(descriptor), function)
        return function

    return decorator


def retry_delay(attempts: int) -> datetime.timedelta | None:
    """How long a failed update waits for its next attempt; ``None`` once it had all of them."""
    if attempts >= MAX_ATTEMPTS:
        return None
    return _RETRY_AFTER[min(attempts, len(_RETRY_AFTER)) - 1]


def describe_error(error: BaseException) -> str:
    """The error in one line, as an operator reads it in a list."""
    return f"{type(error).__name__}: {error}".replace("\n", " ")[:500]


@events.transactional_event_handler(events.WorkflowInstanceStoredEvent)
def request_updates(db: Session, event: events.WorkflowInstanceStoredEvent) -> None:
    projections = projection_registry.of_workflow(event.workflow_name)
    if projections:
        repository_projection.request(db, [(event.instance_id, event.revision)], [projection.name for projection in projections])


def sync_projections(db: Session) -> None:
    repository_projection.sync_projections(db, projection_registry.all())


def _feed_rebuild(db: Session, projection: ProjectionDescriptor) -> int:
    return repository_projection.feed_rebuild(db, projection, PORTION, REBUILD_BACKLOG)


def _derive(projection: ProjectionDescriptor, state: WorkflowInstanceState) -> dict[type, dict[str, dict]]:
    """The rows the function of the projection derives from the state, by table and row key."""
    derived: dict[type, dict[str, dict]] = {model: {} for model in projection.tables}
    returned = projection.project(state)
    try:
        rows = iter(returned)
    except TypeError:
        raise TypeError(f"The projection returned {returned!r} instead of rows. Return [] for no rows.") from None
    for row in rows:
        model = type(row)
        if model not in derived:
            raise ValueError(f"The projection returned a row of {model.__name__}, which is none of its tables.")
        mapped = inspect(row)
        values = {}
        for attribute in mapped.mapper.column_attrs:
            column = attribute.columns[0]
            if column.computed is not None:
                continue
            if attribute.key in mapped.dict:
                values[column.key] = mapped.dict[attribute.key]
            elif column.default is None and column.server_default is None:
                values[column.key] = None
        values["workflow_instance_id"] = state.id
        if not values["row_key"]:
            raise ValueError(f"The projection returned a row of {model.__name__} without a row_key.")
        if values["row_key"] in derived[model]:
            raise ValueError(f"The projection returned two rows of {model.__name__} with the row_key '{values['row_key']}'.")
        derived[model][values["row_key"]] = values
    return derived


def update_projection(db: Session, projection: ProjectionDescriptor, instance_id: uuid.UUID) -> str:
    """Brings the rows of a projection up to date for one workflow instance.

    Returns what became of it: ``published``; ``failed``; ``outdated`` if the
    instance or the definition changed meanwhile, so that the update stays asked
    for; ``busy`` if the instance is being stored right now; ``gone`` if there
    is no such instance any more.
    """
    started = time.monotonic()
    revision = repository_projection.asked_instance_revision(db, projection.name, instance_id)
    if revision is None:
        db.rollback()
        return repository_projection.GONE
    try:
        state = load_instance_state(db, instance_id)
        # The extension runs outside the read transaction.
        db.rollback()
        if state is None:
            return repository_projection.GONE
        revision = state.revision
        derived = _derive(projection, state)
        return repository_projection.publish(db, projection, state, derived, started)
    except WorkflowInstanceBusyException:
        db.rollback()
        return repository_projection.BUSY
    except Exception as error:  # noqa: BLE001 - whatever the function of an extension raises is the failure to record
        db.rollback()
        if isinstance(error, OperationalError) and is_lock_unavailable(error):
            return repository_projection.BUSY
        log.warning("Projection '%s' failed for the workflow instance %s: %s", projection.name, instance_id, describe_error(error))
        return repository_projection.record_failure(db, projection, instance_id, revision, error, started, describe_error(error), retry_delay)


def sweep(db: Session, *, seconds: float = SWEEP_SECONDS) -> dict[str, int]:
    """Works off what is asked of the projections, for a limited time.

    It goes round the projections and takes a portion of each, so that none of
    them holds up the others. Returns how many updates ended in which way.
    """
    deadline = time.monotonic() + seconds
    outcomes: Counter[str] = Counter()
    # What cannot be had in this sweep: an instance that is being stored, an update that broke.
    left_out: dict[str, set[uuid.UUID]] = {}
    moved = True
    while moved and time.monotonic() < deadline:
        moved = False
        for projection in projection_registry.all():
            known_revision = repository_projection.definition_revision(db, projection.name)
            db.rollback()
            if known_revision != projection.revision:
                continue
            if _feed_rebuild(db, projection):
                moved = True
            for instance_id in repository_projection.due(db, projection.name, PORTION, left_out.setdefault(projection.name, set())):
                try:
                    outcome = update_projection(db, projection, instance_id)
                except Exception:
                    log.exception("Updating the projection '%s' broke for the workflow instance %s", projection.name, instance_id)
                    db.rollback()
                    outcome = "broken"
                outcomes[outcome] += 1
                if outcome in (repository_projection.BUSY, "broken"):
                    left_out[projection.name].add(instance_id)
                else:
                    moved = True
                if time.monotonic() >= deadline:
                    break
            db.rollback()
    return dict(outcomes)


def check(db: Session, projection: ProjectionDescriptor) -> tuple[int, list[tuple[uuid.UUID, str]]]:
    """Runs the function of the projection for every instance of its workflow and writes nothing.

    Returns how many instances it went through, and those for which the function
    failed, each with its error. For trying a definition before it goes live.
    """
    checked, failed, last = 0, [], None
    while portion := following_instance_ids(db, projection.workflow, last, PORTION):
        for instance_id in portion:
            try:
                state = load_instance_state(db, instance_id)
                if state is None:
                    continue
                _derive(projection, state)
            except Exception as error:  # noqa: BLE001 - whatever the function raises is what the check reports
                db.rollback()
                failed.append((instance_id, describe_error(error)))
            checked += 1
        last = portion[-1]
        db.rollback()
    return checked, failed


def overview(db: Session) -> list[ProjectionStatus]:
    return repository_projection.overview(db, projection_registry.all())
