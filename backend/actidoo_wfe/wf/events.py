# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Record workflow events in the transaction that caused them."""

import uuid
from collections import defaultdict
from collections.abc import Callable
from contextlib import nullcontext

import pydantic
from sqlalchemy.orm import Session

from actidoo_wfe.async_scheduling import TaskRetryPolicy, attach_task, enqueue_task
from actidoo_wfe.database import SessionLocal


class Event(pydantic.BaseModel):
    pass


class TaskReadyForUserNotificationEvent(Event):
    user_id: uuid.UUID
    task_id: uuid.UUID


class TaskReadyForRoleNotificationEvent(Event):
    task_id: uuid.UUID


class TaskBecameErroneousEvent(Event):
    task_id: uuid.UUID


class WorkflowInstanceStoredEvent(Event):
    instance_id: uuid.UUID
    workflow_name: str
    revision: int


_recorders: dict[type[Event], list[Callable]] = defaultdict(list)


def transactional_event_handler(event_type):
    """Record pending work in the publishing transaction. Perform delivery in a queued task."""

    def register(func):
        _recorders[event_type].append(func)
        return func

    return register


def event_handler(event_type, *, task_name: str | None = None, retry_policy: TaskRetryPolicy | None = None):
    """Register a durable task for one subscriber of this event."""

    def register(func):
        name = task_name or f"{func.__module__}.{func.__qualname__}.{event_type.__name__}"

        def deliver(params):
            func(event=event_type.model_validate(params))

        attach_task(func, name, run=deliver, retry_policy=retry_policy, register_now=True)

        @transactional_event_handler(event_type)
        def record(db, event):
            enqueue_task(db, task_name=name, params=event.model_dump(mode="json"))

        return func

    return register


def publish_event(event: Event, session: Session | None = None):
    """Join the caller's transaction, or commit a standalone publication."""
    if session is None:
        session = SessionLocal()
    with nullcontext() if session.in_transaction() else session.begin():
        for record in _recorders.get(type(event), ()):
            record(session, event)
