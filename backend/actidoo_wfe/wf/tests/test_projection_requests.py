# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""A stored workflow instance asks its projections to follow, in the transaction that stores it."""

import uuid

import pytest
from sqlalchemy import select

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.models import DataProjectionState, ProjectionMixin, extension_model_base
from actidoo_wfe.wf.read_views import workflow_view_instances
from actidoo_wfe.wf.service_projections import register_projection
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

TestBase = extension_model_base("projtest")
FORM1_DATA = {"required_text": "valid text", "short_code": "abc", "trigger_error": False}


class RequestFact(TestBase, ProjectionMixin):
    _ext_table = "request_fact"


class RequestStep(TestBase, ProjectionMixin):
    _ext_table = "request_step"


@pytest.fixture(autouse=True)
def _projections(isolated_projection_registry):
    """Two projections of the one workflow, and none of the other."""
    register_projection(name="facts", workflow="TestFlowBff", revision=1, tables=[RequestFact])(lambda state: [])
    register_projection(name="steps", workflow="TestFlowBff", revision=1, tables=[RequestStep])(lambda state: [])


def _users(db) -> WorkflowDummy:
    return WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user"]})


def _asked(instance_id: uuid.UUID) -> list[tuple]:
    """What is asked of the projections for this instance, as another transaction sees it."""
    state = DataProjectionState
    with SessionMaker() as session:
        asked = select(state.projection, state.status, state.requested_revision, state.attempts).where(state.workflow_instance_id == instance_id).order_by(state.projection)
        return [tuple(row) for row in session.execute(asked)]


def _revision(instance_id: uuid.UUID) -> int | None:
    with SessionMaker() as session:
        return session.scalar(select(workflow_view_instances.c.revision).where(workflow_view_instances.c.id == instance_id))


def test_storing_an_instance_asks_its_projections_to_follow(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        instance_id = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user("anna").user.id)

        # Nothing is asked for while the instance itself is not there for others.
        assert (_revision(instance_id), _asked(instance_id)) == (None, [])
        db.commit()

        revision = _revision(instance_id)
        assert _asked(instance_id) == [("facts", "pending", revision, 0), ("steps", "pending", revision, 0)]


def test_a_change_that_is_rolled_back_asks_for_nothing(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        instance_id = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user("anna").user.id)
        db.rollback()

        assert (_revision(instance_id), _asked(instance_id)) == (None, [])


def test_a_further_change_raises_the_revision_asked_for_in_the_same_row(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user("anna").user.id)
        db.commit()
        started = _revision(instance_id)
        state = DataProjectionState
        waiting_since = db.scalar(select(state.pending_since).where(state.workflow_instance_id == instance_id, state.projection == "facts"))

        users.user("anna").submit(task_data=FORM1_DATA, workflow_instance_id=instance_id)

        submitted = _revision(instance_id)
        assert submitted > started
        assert _asked(instance_id) == [("facts", "pending", submitted, 0), ("steps", "pending", submitted, 0)]
        # The update has been waiting since the first change.
        with SessionMaker() as session:
            assert session.scalar(select(state.pending_since).where(state.workflow_instance_id == instance_id, state.projection == "facts")) == waiting_since


def test_a_workflow_without_projections_asks_for_nothing(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        instance_id = service_application.start_workflow(db=db, name="TestFlow_SelectOne", user_id=users.user("anna").user.id)
        db.commit()

        assert _revision(instance_id) is not None
        assert _asked(instance_id) == []
