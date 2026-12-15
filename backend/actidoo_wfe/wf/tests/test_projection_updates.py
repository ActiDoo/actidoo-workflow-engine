# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Projection updates in the background: what a sweep publishes, and what it leaves alone."""

import datetime
import threading
import time
import uuid

import pytest
import sqlalchemy.types as ty
from sqlalchemy import Computed, delete, select, text, update
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.wf import repository_projection, service_application, service_projections
from actidoo_wfe.wf.models import DataProjection, DataProjectionRun, DataProjectionState, ProjectionMixin, WorkflowInstance, extension_model_base, workflow_view_instances
from actidoo_wfe.wf.service_projections import projection_registry, register_projection
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

TestBase = extension_model_base("projtest")
FORM1_DATA = {"required_text": "valid text", "short_code": "abc", "trigger_error": False}


class UpdateFact(TestBase, ProjectionMixin):
    """One row per instance: what it is like."""

    _ext_table = "update_fact"
    status: Mapped[str | None] = mapped_column(ty.String(20), nullable=True)
    revision: Mapped[int | None] = mapped_column(ty.Integer, nullable=True)
    short_code: Mapped[str | None] = mapped_column(ty.String(20), nullable=True)


class UpdateStep(TestBase, ProjectionMixin):
    """One row per user task that is waiting."""

    _ext_table = "update_step"
    title: Mapped[str | None] = mapped_column(ty.String(100), nullable=True)
    quantity: Mapped[int | None] = mapped_column("amount", key="quantity", server_default="7")
    doubled: Mapped[int | None] = mapped_column(Computed("amount * 2"))
    unit: Mapped[str] = mapped_column(ty.String(10), default="items")


class Stray(TestBase, ProjectionMixin):
    _ext_table = "update_stray"


# What the projection does besides deriving its rows. A test sets it; the fixture clears it.
_during: dict = {}


@pytest.fixture(autouse=True)
def _projection(isolated_projection_registry):
    @register_projection(name="facts", workflow="TestFlowBff", revision=1, tables=[UpdateFact, UpdateStep])
    def facts(state):
        if "do" in _during:
            _during.pop("do")(state)
        if "rows" in _during:
            return _during["rows"](state)
        form1 = next((task.data for task in state.tasks if task.task_name == "Form1" and task.status == "completed"), {})
        waiting = [UpdateStep(row_key=task.task_name, title=task.title) for task in state.tasks if task.is_user_task and task.status == "ready"]
        return [UpdateFact(row_key="instance", status=state.status, revision=state.revision, short_code=form1.get("short_code")), *waiting]

    yield
    _during.clear()


def _users(db) -> WorkflowDummy:
    for model in (UpdateFact, UpdateStep, Stray):
        model.__table__.create(bind=SessionMaker.kw["bind"], checkfirst=True)
    service_projections.sync_projections(db)
    return WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user"], "admin": ["wf-admin"]})


def _start(db, users: WorkflowDummy) -> uuid.UUID:
    instance_id = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user("anna").user.id)
    db.commit()
    return instance_id


def _cancel(session, users: WorkflowDummy, instance_id: uuid.UUID) -> None:
    """A change of the instance by someone else, in a session and a transaction of their own."""
    service_application.admin_cancel_workflow(db=session, user_id=users.user("admin").user.id, workflow_instance_id=instance_id, reason="test")
    session.commit()


def _revision(instance_id: uuid.UUID) -> int | None:
    with SessionMaker() as session:
        return session.scalar(select(workflow_view_instances.c.revision).where(workflow_view_instances.c.id == instance_id))


def _published(instance_id: uuid.UUID) -> tuple[dict | None, dict[str, str | None]]:
    """The fact of the instance and its waiting steps, as another transaction sees them."""
    with SessionMaker() as session:
        fact = session.execute(select(UpdateFact.status, UpdateFact.revision, UpdateFact.short_code).where(UpdateFact.workflow_instance_id == instance_id)).mappings().first()
        steps = {row.row_key: row.title for row in session.execute(select(UpdateStep.row_key, UpdateStep.title).where(UpdateStep.workflow_instance_id == instance_id))}
        return (dict(fact) if fact else None), steps


def _asked(instance_id: uuid.UUID) -> DataProjectionState | None:
    with SessionMaker() as session:
        return session.get(DataProjectionState, (instance_id, "facts"))


def _runs(instance_id: uuid.UUID) -> list[tuple]:
    run = DataProjectionRun
    with SessionMaker() as session:
        return [tuple(row) for row in session.execute(select(run.outcome, run.workflow_revision, run.row_count).where(run.workflow_instance_id == instance_id).order_by(run.id))]


def _make_due(instance_id: uuid.UUID) -> None:
    """As if the time until the next attempt had passed."""
    with SessionMaker() as session:
        state = DataProjectionState
        session.execute(update(state).where(state.workflow_instance_id == instance_id).values(next_attempt_at=repository_projection._now() - datetime.timedelta(seconds=1)))
        session.commit()


# --- Publishing ------------------------------------------------------------


def test_a_sweep_publishes_the_rows_of_what_was_stored(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        revision = _revision(instance_id)
        assert _published(instance_id) == (None, {})

        assert service_projections.sweep(db) == {"published": 1}

        assert _published(instance_id) == ({"status": "running", "revision": revision, "short_code": None}, {"Form1": "Form 1"})
        asked = _asked(instance_id)
        assert (asked.status, asked.processed_revision, asked.processed_projection_revision, asked.pending_since, asked.attempts) == ("current", revision, 1, None, 0)
        assert _runs(instance_id) == [("published", revision, 2)]
        with SessionMaker() as session:
            assert session.get(DataProjection, "facts").last_success_at is not None
        # Nothing is asked for any more.
        assert service_projections.sweep(db) == {}


def test_a_change_replaces_the_rows_by_what_differs(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        service_projections.sweep(db)

        users.user("anna").submit(task_data=FORM1_DATA, workflow_instance_id=instance_id)
        assert service_projections.sweep(db) == {"published": 1}

        # The fact is updated, the step that is over is removed and the new one added.
        assert _published(instance_id) == ({"status": "running", "revision": _revision(instance_id), "short_code": "abc"}, {"Form2": "Form 2"})


def test_deleting_an_instance_removes_its_rows_and_what_was_asked(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        other = _start(db, users)
        service_projections.sweep(db)

        db.execute(delete(WorkflowInstance).where(WorkflowInstance.id == instance_id))
        db.commit()

        assert (_published(instance_id), _asked(instance_id)) == ((None, {}), None)
        assert _published(other)[0] is not None


def test_omitted_projection_fields_use_database_defaults_and_explicit_null_is_written(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        instance_id = _start(db, _users(db))
        projection = projection_registry.get("facts")
        columns = select(UpdateStep.quantity, UpdateStep.doubled, UpdateStep.unit).where(UpdateStep.workflow_instance_id == instance_id)
        cases = [({}, (7, 14, "items")), ({"quantity": 3, "unit": "bags"}, (3, 6, "bags")), ({"quantity": None}, (None, None, "items")), ({}, (7, 14, "items"))]
        for fields, expected in cases:
            _during["rows"] = lambda state, fields=fields: [UpdateStep(row_key="item", **fields)]
            assert service_projections.update_projection(db, projection, instance_id) == "published"
            assert tuple(db.execute(columns).one()) == expected


# --- Failures --------------------------------------------------------------


def test_unreadable_stored_data_uses_the_projection_retry_budget(db_engine_ctx, monkeypatch):
    def unreadable(db, instance_id):
        raise ValueError("Unreadable stored state")

    with db_engine_ctx():
        db = SessionLocal()
        instance_id = _start(db, _users(db))
        revision = _revision(instance_id)
        monkeypatch.setattr(service_projections, "load_instance_state", unreadable)
        for attempts in (1, 2, 3):
            _make_due(instance_id)
            assert service_projections.sweep(db) == {"failed": 1}
            assert _asked(instance_id).attempts == attempts
        assert _asked(instance_id).status == "failed"
        assert _runs(instance_id) == [("failed", revision, None)] * 3
        assert service_projections.sweep(db) == {}
        assert service_projections.check(db, projection_registry.get("facts")) == (1, [(instance_id, "ValueError: Unreadable stored state")])


def test_a_failing_projection_leaves_the_change_and_the_published_rows(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        service_projections.sweep(db)
        before = _published(instance_id)

        def fail(state):
            raise RuntimeError("no fact today")

        _during["rows"] = fail
        users.user("anna").submit(task_data=FORM1_DATA, workflow_instance_id=instance_id)
        submitted = _revision(instance_id)

        assert service_projections.sweep(db) == {"failed": 1}

        # The change stands, and readers keep what was published last.
        assert submitted > before[0]["revision"]
        assert _published(instance_id) == before
        asked = _asked(instance_id)
        assert (asked.status, asked.attempts, asked.error, asked.processed_revision) == ("pending", 1, "RuntimeError: no fact today", before[0]["revision"])
        assert asked.next_attempt_at - asked.last_attempt_at == datetime.timedelta(minutes=1)
        with SessionMaker() as session:
            failed = session.execute(select(DataProjectionRun).where(DataProjectionRun.outcome == "failed")).scalar_one()
            assert (failed.workflow_revision, failed.row_count, "RuntimeError: no fact today" in failed.detail) == (submitted, None, True)
        # The next attempt is not due yet.
        assert service_projections.sweep(db) == {}


def test_an_update_gives_up_after_three_attempts_until_the_instance_changes(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)

        def fail(state):
            raise RuntimeError("no fact today")

        _during["rows"] = fail
        waits = []
        for _ in range(3):
            assert service_projections.sweep(db) == {"failed": 1}
            asked = _asked(instance_id)
            waits.append((asked.status, asked.attempts, asked.next_attempt_at - asked.last_attempt_at if asked.next_attempt_at else None))
            _make_due(instance_id)

        assert waits == [("pending", 1, datetime.timedelta(minutes=1)), ("pending", 2, datetime.timedelta(minutes=10)), ("failed", 3, None)]
        assert service_projections.sweep(db) == {}

        # A change of the instance asks anew, with all attempts.
        _during.clear()
        users.user("anna").submit(task_data=FORM1_DATA, workflow_instance_id=instance_id)
        assert (_asked(instance_id).status, _asked(instance_id).attempts) == ("pending", 0)
        assert service_projections.sweep(db) == {"published": 1}
        asked = _asked(instance_id)
        assert (asked.status, asked.error, _published(instance_id)[0]["short_code"]) == ("current", None, "abc")


@pytest.mark.parametrize("failing", ["function", "stored state"])
def test_a_failure_counts_for_an_instance_that_was_stored_without_asking_anew(db_engine_ctx, monkeypatch, failing):
    def fail(*args):
        raise RuntimeError("no fact today")

    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        # The rebuild of the new projection is over, so it asks for nothing any more.
        assert service_projections.sweep(db) == {"published": 1}
        users.user("anna").submit(task_data=FORM1_DATA, workflow_instance_id=instance_id)
        # A process that does not know the projection stores the instance: the revision rises, nothing is asked.
        with SessionMaker() as session:
            session.execute(update(WorkflowInstance).where(WorkflowInstance.id == instance_id).values(revision=WorkflowInstance.revision + 1))
            session.commit()
        stored = _revision(instance_id)
        assert _asked(instance_id).requested_revision < stored

        if failing == "function":
            _during["rows"] = fail
        else:
            monkeypatch.setattr(service_projections, "load_instance_state", fail)
        assert service_projections.sweep(db) == {"failed": 1}

        asked = _asked(instance_id)
        assert (asked.status, asked.attempts, asked.error) == ("pending", 1, "RuntimeError: no fact today")
        assert _runs(instance_id)[1:] == [("failed", stored, None)]


@pytest.mark.parametrize(
    ("rows", "error"),
    [
        (lambda state: [Stray(row_key="x")], "ValueError: The projection returned a row of Stray, which is none of its tables."),
        (lambda state: [UpdateStep(row_key="a"), UpdateStep(row_key="a")], "ValueError: The projection returned two rows of UpdateStep with the row_key 'a'."),
        (lambda state: [UpdateFact(status="running")], "ValueError: The projection returned a row of UpdateFact without a row_key."),
    ],
)
def test_rows_that_do_not_fit_the_projection_fail_the_update(db_engine_ctx, rows, error):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        _during["rows"] = rows

        assert service_projections.sweep(db) == {"failed": 1}

        assert (_asked(instance_id).error, _published(instance_id)) == (error, (None, {}))


def _no_rows(state):
    return
    yield


# None is what a function returns that forgot its return.
@pytest.mark.parametrize("returned", [None, False, 0])
@pytest.mark.parametrize("empty", [lambda state: [], _no_rows])
def test_returning_no_rows_fails_the_update_and_an_empty_result_removes_the_rows(db_engine_ctx, returned, empty):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        service_projections.sweep(db)
        before = _published(instance_id)

        _during["rows"] = lambda state: returned
        users.user("anna").submit(task_data=FORM1_DATA, workflow_instance_id=instance_id)
        assert service_projections.sweep(db) == {"failed": 1}
        assert (_asked(instance_id).error, _published(instance_id)) == (f"TypeError: The projection returned {returned} instead of rows. Return [] for no rows.", before)

        _during["rows"] = empty
        _make_due(instance_id)
        assert service_projections.sweep(db) == {"published": 1}
        assert _published(instance_id) == (None, {})


# --- Changes in between ----------------------------------------------------


@pytest.mark.parametrize("change", ["instance", "definition"])
def test_an_outdated_failure_does_not_consume_a_retry(db_engine_ctx, change):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        projection = projection_registry.get("facts")

        attempted_revision = _revision(instance_id)

        def change_then_fail(state):
            with SessionMaker() as session:
                if change == "instance":
                    _cancel(session, users, instance_id)
                else:
                    session.execute(update(DataProjection).where(DataProjection.name == "facts").values(revision=2))
                    session.commit()
            raise RuntimeError("old input")

        _during["do"] = change_then_fail
        assert service_projections.update_projection(db, projection, instance_id) == "outdated"
        asked = _asked(instance_id)
        assert (asked.status, asked.requested_revision, asked.attempts, asked.error) == ("pending", _revision(instance_id), 0, None)
        assert _runs(instance_id) == [("failed", attempted_revision, None)]
        assert asked.next_attempt_at <= datetime.datetime.now(datetime.timezone.utc)
        if change == "instance":
            assert service_projections.update_projection(db, projection, instance_id) == "published"


def test_rows_derived_from_an_older_state_are_not_published(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        projection = projection_registry.get("facts")
        # While the function computes, the instance changes.
        _during["do"] = lambda state: _cancel(SessionLocal(), users, instance_id)

        assert service_projections.update_projection(db, projection, instance_id) == "outdated"

        cancelled = _revision(instance_id)
        asked = _asked(instance_id)
        assert (_published(instance_id), asked.status, asked.requested_revision, asked.attempts) == ((None, {}), "pending", cancelled, 0)
        # The update is still asked for, and the next attempt sees the change.
        assert service_projections.update_projection(db, projection, instance_id) == "published"
        assert _published(instance_id) == ({"status": "cancelled", "revision": cancelled, "short_code": None}, {})


def test_a_change_committed_while_the_publisher_begins_is_not_overwritten(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        projection = projection_registry.get("facts")
        lock_instance_revision = repository_projection.lock_instance_revision

        def changed_meanwhile(db, instance_id):
            """The publisher has begun its transaction when someone else stores the instance."""
            db.execute(text("SELECT 1 FROM workflow_instances LIMIT 1")).all()
            changing = threading.Thread(target=lambda: _cancel(SessionMaker(), users, instance_id))
            changing.start()
            changing.join(timeout=30)
            return lock_instance_revision(db, instance_id)

        monkeypatch.setattr(repository_projection, "lock_instance_revision", changed_meanwhile)

        # The publisher takes the revision as it is now, not as its transaction first saw it.
        assert service_projections.update_projection(db, projection, instance_id) == "outdated"

        asked = _asked(instance_id)
        assert (asked.status, asked.requested_revision, _published(instance_id)) == ("pending", _revision(instance_id), (None, {}))


def test_a_newer_definition_stops_a_process_that_knows_an_older_one(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        db.execute(update(DataProjection).where(DataProjection.name == "facts").values(revision=2))
        db.commit()

        assert service_projections.sweep(db) == {}
        assert service_projections.update_projection(db, projection_registry.get("facts"), instance_id) == "outdated"
        assert (_asked(instance_id).status, _published(instance_id)) == ("pending", (None, {}))

        # Its own start does not lower what the database knows.
        service_projections.sync_projections(db)
        with SessionMaker() as session:
            assert session.get(DataProjection, "facts").revision == 2


# --- Locks -----------------------------------------------------------------


def test_an_instance_that_is_being_stored_is_left_for_the_next_sweep(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)

        with SessionMaker() as storing:
            storing.execute(select(WorkflowInstance.id).where(WorkflowInstance.id == instance_id).with_for_update()).all()
            began = time.monotonic()
            assert service_projections.sweep(db) == {"busy": 1}
            # It neither waits for the lock nor counts as an attempt.
            assert time.monotonic() - began < 2
            storing.rollback()

        assert (_asked(instance_id).status, _asked(instance_id).attempts, _published(instance_id)) == ("pending", 0, (None, {}))
        assert service_projections.sweep(db) == {"published": 1}


def test_a_change_waits_for_the_publisher_and_then_asks_anew(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users)
        started = _revision(instance_id)
        failures = []

        def change():
            try:
                _cancel(SessionMaker(), users, instance_id)
            except Exception as error:  # noqa: BLE001 - inspected in the main thread
                failures.append(error)

        changing = threading.Thread(target=change)
        measured = repository_projection._milliseconds_since

        def hold_the_locks(began):
            # The publisher holds the instance and what is asked of it; the change has to wait.
            changing.start()
            time.sleep(0.5)
            assert changing.is_alive()
            return measured(began)

        monkeypatch.setattr(repository_projection, "_milliseconds_since", hold_the_locks)

        assert service_projections.update_projection(db, projection_registry.get("facts"), instance_id) == "published"
        changing.join(timeout=30)

        assert failures == []
        assert _published(instance_id)[0]["revision"] == started
        asked = _asked(instance_id)
        assert (asked.status, asked.processed_revision, asked.requested_revision) == ("pending", started, _revision(instance_id))


def test_publishing_and_deleting_instances_at_once_ends_without_a_deadlock(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        deleted, kept = _start(db, users), _start(db, users)
        projection = projection_registry.get("facts")
        together = threading.Barrier(3, timeout=30)
        outcomes, failures = {}, []

        def run(name, work):
            try:
                together.wait()
                with SessionMaker() as session:
                    outcomes[name] = work(session)
                    session.commit()
            except Exception as error:  # noqa: BLE001 - inspected in the main thread
                failures.append((name, error))

        threads = [
            threading.Thread(target=run, args=("deleted", lambda session: service_projections.update_projection(session, projection, deleted))),
            threading.Thread(target=run, args=("kept", lambda session: service_projections.update_projection(session, projection, kept))),
            threading.Thread(target=run, args=("delete", lambda session: session.execute(delete(WorkflowInstance).where(WorkflowInstance.id == deleted)).rowcount)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert failures == []
        assert (outcomes["kept"], outcomes["delete"]) == ("published", 1)
        assert outcomes["deleted"] in ("published", "gone", "busy")
        assert (_published(deleted), _asked(deleted)) == ((None, {}), None)
        assert _published(kept)[0]["status"] == "running"
