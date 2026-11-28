# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The history of projection runs is limited in time and number; what failed is not history."""

import datetime
import uuid

from sqlalchemy import select

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.wf import repository_projection, service_application
from actidoo_wfe.wf.models import DataProjectionRun, DataProjectionState
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


def _instance(db) -> uuid.UUID:
    users = WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user"]})
    instance_id = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user("anna").user.id)
    db.commit()
    return instance_id


def _run(db, instance_id: uuid.UUID, days_ago: int, outcome="published") -> int:
    run = DataProjectionRun(
        projection="facts",
        workflow_instance_id=instance_id,
        outcome=outcome,
        workflow_revision=1,
        projection_revision=1,
        finished_at=repository_projection._now() - datetime.timedelta(days=days_ago),
        duration_ms=5,
    )
    db.add(run)
    db.commit()
    return run.id


def _kept() -> list[int]:
    with SessionMaker() as session:
        return list(session.scalars(select(DataProjectionRun.id).order_by(DataProjectionRun.id)))


def test_runs_that_are_too_old_or_too_many_are_removed(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        instance_id = _instance(db)
        old = [_run(db, instance_id, days_ago=11), _run(db, instance_id, days_ago=30), _run(db, instance_id, days_ago=12)]
        recent = [_run(db, instance_id, days_ago=days) for days in (9, 3, 2, 1, 0)]
        # Several transactions' worth, to see that it goes on until it is done.
        monkeypatch.setattr(repository_projection, "CLEANUP_PORTION", 2)

        assert repository_projection.clean_history(db, days=10, rows=100) == len(old)
        assert _kept() == recent

        # Of what is recent enough, the newest stay.
        assert repository_projection.clean_history(db, days=10, rows=3) == 2
        assert _kept() == recent[-3:]
        assert repository_projection.clean_history(db, days=10, rows=3) == 0


def test_runs_of_instances_that_are_gone_are_removed(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        kept = _run(db, _instance(db), days_ago=1)
        _run(db, uuid.uuid4(), days_ago=1)

        assert repository_projection.clean_history(db, days=10, rows=100) == 1
        assert _kept() == [kept]


def test_what_failed_stays_recorded_when_its_runs_are_gone(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        instance_id = _instance(db)
        db.add(DataProjectionState(workflow_instance_id=instance_id, projection="facts", status="failed", requested_revision=1, attempts=3, error="RuntimeError: no fact today"))
        _run(db, instance_id, days_ago=40, outcome="failed")

        assert repository_projection.clean_history(db, days=10, rows=100) == 1

        with SessionMaker() as session:
            failed = session.get(DataProjectionState, (instance_id, "facts"))
            assert (failed.status, failed.attempts, failed.error) == ("failed", 3, "RuntimeError: no fact today")
