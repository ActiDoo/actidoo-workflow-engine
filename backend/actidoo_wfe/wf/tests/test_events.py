# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import uuid
from collections import defaultdict

import pytest
from sqlalchemy import select

from actidoo_wfe import async_scheduling
from actidoo_wfe.async_scheduling import TaskQueue, TaskResult, TaskRetryPolicy, enqueue_task
from actidoo_wfe.database import SessionMaker
from actidoo_wfe.testing.utils import drain_task_queue
from actidoo_wfe.wf import events


@pytest.fixture
def delivered(monkeypatch):
    monkeypatch.setattr(events, "_recorders", defaultdict(list))
    monkeypatch.setattr(async_scheduling, "task_registry", async_scheduling.task_registry.copy())
    seen = []

    @events.event_handler(events.TaskBecameErroneousEvent)
    def capture(event):
        seen.append(event)

    return seen


def _event():
    return events.TaskBecameErroneousEvent(task_id=uuid.uuid4())


def _queued():
    with SessionMaker() as reader:
        return list(reader.scalars(select(TaskQueue.id)))


def test_one_durable_task_per_handler(db_engine_ctx, delivered):
    second = []

    @events.event_handler(events.TaskBecameErroneousEvent)
    def another(event):
        second.append(event)

    with db_engine_ctx(), SessionMaker() as writer:
        event = _event()
        with writer.begin():
            events.publish_event(event, writer)
            assert _queued() == []
        assert len(_queued()) == 2
        assert delivered == second == []
        drain_task_queue()
        assert delivered == second == [event]
        assert _queued() == []


def test_standalone_publication_starts_its_own_transaction(db_engine_ctx, delivered):
    with db_engine_ctx(), SessionMaker() as writer:
        event = _event()
        events.publish_event(event, writer)
        drain_task_queue()
        assert delivered == [event]


def test_closing_an_uncommitted_session_discards_events(db_engine_ctx, delivered):
    with db_engine_ctx():
        with SessionMaker.begin() as writer:
            events.publish_event(_event(), writer)
            writer.rollback()
        with SessionMaker() as writer:
            writer.begin()
            events.publish_event(_event(), writer)
        assert _queued() == []


def test_savepoint_events_follow_their_transaction(db_engine_ctx, delivered):
    with db_engine_ctx(), SessionMaker() as writer:
        outer, kept, discarded = _event(), _event(), _event()
        with writer.begin():
            events.publish_event(outer, writer)
            with writer.begin_nested():
                events.publish_event(kept, writer)
            preview = writer.begin_nested()
            with writer.begin_nested():
                events.publish_event(discarded, writer)
            preview.rollback()
            assert _queued() == []
        drain_task_queue()
        assert {event.task_id for event in delivered} == {outer.task_id, kept.task_id}
        assert len(delivered) == 2


@pytest.mark.parametrize(("limit", "error", "expected"), [(0, TimeoutError, 0), (1, ValueError, 0), (1, TimeoutError, 1)])
def test_subscriber_retry_policy_applies_to_the_named_task(db_engine_ctx, delivered, limit, error, expected):
    policy = TaskRetryPolicy(retry_delay_seconds=600, max_retries=limit, retry_on=(TimeoutError,))

    @events.event_handler(events.TaskReadyForRoleNotificationEvent, task_name="test.delivery", retry_policy=policy)
    def reject(event):
        raise error("delivery failed")

    with db_engine_ctx(), SessionMaker() as writer:
        events.publish_event(events.TaskReadyForRoleNotificationEvent(task_id=uuid.uuid4()), writer)
        drain_task_queue()
        assert len(_queued()) == expected
        with SessionMaker() as observer:
            result = observer.scalars(select(TaskResult)).one()
            assert result.name == "test.delivery" and result.is_error
            assert error.__name__ in result.error_log


def test_worker_keeps_work_until_a_matching_handler_is_available(db_engine_ctx, delivered):
    event = _event()
    with db_engine_ctx(), SessionMaker.begin() as writer:
        enqueue_task(writer, task_name="test.new_handler", params=event.model_dump(mode="json"))
        writer.commit()
        drain_task_queue()
        assert len(_queued()) == 1

        @events.event_handler(events.TaskBecameErroneousEvent, task_name="test.new_handler")
        def newly_available(event):
            delivered.append(event)

        drain_task_queue()
        assert delivered == [event]
        assert _queued() == []


def test_large_multibyte_error_completes_a_task_without_retry(db_engine_ctx, delivered):
    policy = TaskRetryPolicy(retry_delay_seconds=1, max_retries=0)

    @events.event_handler(events.TaskReadyForRoleNotificationEvent, task_name="test.large_error", retry_policy=policy)
    def fail(event):
        delivered.append(event)
        raise ValueError("€" * 30_000 + " end of diagnostic")

    with db_engine_ctx(), SessionMaker() as writer:
        event = events.TaskReadyForRoleNotificationEvent(task_id=uuid.uuid4())
        events.publish_event(event, writer)
        drain_task_queue()
        assert delivered == [event] and _queued() == []
        result = writer.scalars(select(TaskResult).where(TaskResult.name == "test.large_error")).one()
        assert result.is_error and len(result.error_log.encode("utf-8")) <= 65_535
        assert "traceback truncated" in result.error_log and result.error_log.rstrip().endswith("end of diagnostic")
