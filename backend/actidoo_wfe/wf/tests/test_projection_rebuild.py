# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Rebuilding a projection: for the workflow instances that exist when it is new or its revision is raised."""

import uuid
from dataclasses import replace

import pytest
import sqlalchemy.types as ty
from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.wf import repository, repository_projection, service_application, service_projections
from actidoo_wfe.wf.models import DataProjection, DataProjectionRun, DataProjectionState, ProjectionMixin, WorkflowInstance, extension_model_base
from actidoo_wfe.wf.service_projections import projection_registry, register_projection
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

TestBase = extension_model_base("projtest")


class RebuildFact(TestBase, ProjectionMixin):
    _ext_table = "rebuild_fact"
    made_by: Mapped[str | None] = mapped_column(ty.String(20), nullable=True)


class RebuildNote(TestBase, ProjectionMixin):
    _ext_table = "rebuild_note"


@pytest.fixture(autouse=True)
def _own_registrations(isolated_projection_registry):
    pass


def _register(revision=1, made_by="first"):
    projection_registry.clear()
    register_projection(name="facts", workflow="TestFlowBff", revision=revision, tables=[RebuildFact])(lambda state: [RebuildFact(row_key="instance", made_by=made_by)])


def _instances(db, count: int) -> list[uuid.UUID]:
    """Instances that exist before the projection does, in the order of their ids."""
    for model in (RebuildFact, RebuildNote):
        model.__table__.create(bind=SessionMaker.kw["bind"], checkfirst=True)
    users = WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user"]})
    started = [service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user("anna").user.id) for _ in range(count)]
    db.commit()
    return sorted(started)


def _facts() -> dict[uuid.UUID, str | None]:
    with SessionMaker() as session:
        return {row.workflow_instance_id: row.made_by for row in session.execute(select(RebuildFact.workflow_instance_id, RebuildFact.made_by))}


def _known() -> DataProjection:
    with SessionMaker() as session:
        return session.get(DataProjection, "facts")


def _asked() -> set[uuid.UUID]:
    with SessionMaker() as session:
        return set(session.scalars(select(DataProjectionState.workflow_instance_id).where(DataProjectionState.projection == "facts")))


@pytest.mark.parametrize("revision", [1, 2])
def test_a_projection_name_keeps_its_workflow(db_engine_ctx, revision):
    with db_engine_ctx():
        db = SessionLocal()
        instances = _instances(db, 1)
        _register()
        service_projections.sync_projections(db)
        assert service_projections.sweep(db) == {"published": 1}
        changed = replace(projection_registry.get("facts"), workflow="TestFlow_TimerEvent", revision=revision)
        projection_registry.clear()
        projection_registry.register(changed)
        with pytest.raises(ValueError, match="belongs to workflow 'TestFlowBff'"):
            service_projections.sync_projections(db)
        assert (_known().workflow_name, _known().revision) == ("TestFlowBff", 1)
        assert _facts() == {instances[0]: "first"}


def test_a_new_projection_is_built_for_the_instances_that_exist(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        instances = _instances(db, 3)
        # Nothing asked for them: the projection was not there when they were stored.
        assert _asked() == set()

        _register()
        service_projections.sync_projections(db)
        assert (_known().revision, _known().rebuild_finished_at) == (1, None)

        assert service_projections.sweep(db) == {"published": 3}

        assert _facts() == dict.fromkeys(instances, "first")
        assert (_known().rebuild_position, _known().rebuild_finished_at is not None) == (instances[-1], True)


def test_a_raised_revision_builds_every_instance_anew(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        instances = _instances(db, 2)
        _register()
        service_projections.sync_projections(db)
        service_projections.sweep(db)
        finished = _known().rebuild_finished_at

        # A start with the same definition changes nothing.
        service_projections.sync_projections(db)
        assert (_known().rebuild_finished_at, service_projections.sweep(db)) == (finished, {})

        _register(revision=2, made_by="second")
        service_projections.sync_projections(db)
        assert (_known().revision, _known().rebuild_finished_at, _known().rebuild_position) == (2, None, None)
        # Until an instance is built anew, readers keep its rows of the revision before.
        assert _facts() == dict.fromkeys(instances, "first")

        assert service_projections.sweep(db) == {"published": 2}

        assert _facts() == dict.fromkeys(instances, "second")
        with SessionMaker() as session:
            assert set(session.scalars(select(DataProjectionState.processed_projection_revision))) == {2}


def test_a_rebuild_goes_on_where_it_stopped(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        instances = _instances(db, 5)
        _register()
        service_projections.sync_projections(db)
        monkeypatch.setattr(service_projections, "PORTION", 2)
        facts = projection_registry.get("facts")

        progress = []
        for _ in range(4):
            asked = service_projections._feed_rebuild(db, facts)
            progress.append((asked, _known().rebuild_position, _known().rebuild_finished_at is not None, _asked()))

        # A portion at a time in the order of the ids, and done once none follow.
        assert progress == [
            (2, instances[1], False, set(instances[:2])),
            (2, instances[3], False, set(instances[:4])),
            (1, instances[4], True, set(instances)),
            (0, instances[4], True, set(instances)),
        ]


def test_a_rebuild_waits_while_enough_updates_are_due(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        instances = _instances(db, 4)
        _register()
        service_projections.sync_projections(db)
        monkeypatch.setattr(service_projections, "PORTION", 2)
        monkeypatch.setattr(service_projections, "REBUILD_BACKLOG", 2)
        facts = projection_registry.get("facts")

        assert service_projections._feed_rebuild(db, facts) == 2
        # Two updates are waiting: the rebuild asks for no more until they are worked off.
        assert service_projections._feed_rebuild(db, facts) == 0
        assert _asked() == set(instances[:2])

        for instance_id in instances[:2]:
            assert service_projections.update_projection(db, facts, instance_id) == "published"
        assert service_projections._feed_rebuild(db, facts) == 2
        assert _asked() == set(instances)


def test_a_rebuild_goes_on_past_updates_that_wait_for_a_later_attempt(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        instances = _instances(db, 3)

        def project(state):
            if state.id in instances[:2]:
                raise ValueError("an old instance the function cannot read")
            return [RebuildFact(row_key="instance", made_by="first")]

        projection_registry.clear()
        register_projection(name="facts", workflow="TestFlowBff", revision=1, tables=[RebuildFact])(project)
        service_projections.sync_projections(db)
        monkeypatch.setattr(service_projections, "PORTION", 1)
        monkeypatch.setattr(service_projections, "REBUILD_BACKLOG", 2)

        service_projections.sweep(db)

        # The two failed updates are not due before their next attempt, so they hold nothing back.
        assert _facts() == {instances[2]: "first"}
        assert _known().rebuild_finished_at is not None


def test_a_worker_of_the_revision_before_leaves_the_new_rebuild_its_position(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        instances = _instances(db, 3)
        # All of it happens within one second, so both rebuilds started at the same time.
        now = repository_projection._now()
        monkeypatch.setattr(repository_projection, "_now", lambda: now)
        _register()
        service_projections.sync_projections(db)
        first = projection_registry.get("facts")
        assert repository_projection.feed_rebuild(db, first, 1, 100) == 1
        assert service_projections.update_projection(db, first, instances[0]) == "published"
        follow = repository_projection.lock_following_instances

        def follow_then_raise_the_revision(*args, **kwargs):
            following = follow(*args, **kwargs)
            with SessionMaker() as other:
                _register(revision=2, made_by="second")
                service_projections.sync_projections(other)
            return following

        # Another process raises the revision after the worker read its position and before it writes the next.
        with monkeypatch.context() as patch:
            patch.setattr(repository_projection, "lock_following_instances", follow_then_raise_the_revision)
            repository_projection.feed_rebuild(db, first, 10, 100)
        assert (_known().revision, _known().rebuild_position, _known().rebuild_finished_at) == (2, None, None)

        service_projections.sweep(db)

        # The first instance was built at revision 1 already; the new rebuild did not pass it over.
        assert _facts() == dict.fromkeys(instances, "second")
        assert _known().rebuild_finished_at is not None


def test_a_rebuild_stops_before_an_instance_that_is_being_stored(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        instances = _instances(db, 3)
        _register()
        service_projections.sync_projections(db)
        facts = projection_registry.get("facts")

        with SessionMaker() as storing:
            storing.execute(select(WorkflowInstance.id).where(WorkflowInstance.id == instances[1]).with_for_update()).all()
            # Whoever stores it may yet roll back, so the rebuild does not pass it over.
            assert service_projections._feed_rebuild(db, facts) == 1
            assert (_known().rebuild_position, _known().rebuild_finished_at, _asked()) == (instances[0], None, {instances[0]})
            assert service_projections._feed_rebuild(db, facts) == 0
            storing.rollback()

        assert service_projections._feed_rebuild(db, facts) == 2
        assert (_known().rebuild_finished_at is not None, _asked()) == (True, set(instances))


def test_a_rebuild_leaves_room_for_the_changes_of_other_projections(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        instances = _instances(db, 3)
        # The notes are up to date; then one instance changes, and the facts are new.
        projection_registry.clear()
        register_projection(name="notes", workflow="TestFlowBff", revision=1, tables=[RebuildNote])(lambda state: [RebuildNote(row_key="instance")])
        service_projections.sync_projections(db)
        service_projections.sweep(db)
        register_projection(name="facts", workflow="TestFlowBff", revision=1, tables=[RebuildFact])(lambda state: [RebuildFact(row_key="instance", made_by="first")])
        service_projections.sync_projections(db)
        workflow = repository.load_workflow_instance(db, instances[0], for_update=True)
        workflow.data["reviewed"] = True
        repository.store_workflow_instance(db, workflow)
        db.commit()
        with SessionMaker() as session:
            before = session.scalar(select(DataProjectionRun.id).order_by(DataProjectionRun.id.desc()).limit(1))
        monkeypatch.setattr(service_projections, "PORTION", 1)

        service_projections.sweep(db)

        # Each round takes a portion of every projection: the change is not last in line.
        with SessionMaker() as session:
            order = list(session.scalars(select(DataProjectionRun.projection).where(DataProjectionRun.id > before).order_by(DataProjectionRun.id)))
        assert order[:2] in (["facts", "notes"], ["notes", "facts"])
        assert sorted(order) == ["facts", "facts", "facts", "notes"]
