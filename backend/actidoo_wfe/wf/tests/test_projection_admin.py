# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""What an administrator sees and does about projections, through the Data Admin BFF."""

import uuid

import pytest
import sqlalchemy.types as ty
from sqlalchemy import update
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.fastapi import app
from actidoo_wfe.wf import repository_projection, service_application, service_projections
from actidoo_wfe.wf.models import DataProjection, DataProjectionState, ProjectionMixin, extension_model_base
from actidoo_wfe.wf.service_projections import register_projection
from actidoo_wfe.wf.tests.helpers.client import Client
from actidoo_wfe.wf.tests.helpers.overrides import disable_role_check, override_get_user
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

TestBase = extension_model_base("projtest")


class AdminFact(TestBase, ProjectionMixin):
    _ext_table = "admin_fact"
    status: Mapped[str | None] = mapped_column(ty.String(20), nullable=True)


class AdminOwned(TestBase, ProjectionMixin):
    _ext_table = "admin_owned"


# Set by a test to make the projection fail.
_broken: list = []


@pytest.fixture(autouse=True)
def _projections(isolated_projection_registry):
    @register_projection(name="facts", workflow="TestFlowBff", revision=1, tables=[AdminFact])
    def facts(state):
        if _broken:
            raise RuntimeError("no fact today")
        return [AdminFact(row_key="instance", status=state.status)]

    register_projection(name="owned", workflow="TestFlowNumberRange", revision=1, tables=[AdminOwned])(lambda state: [])
    yield
    _broken.clear()


def _users(db) -> WorkflowDummy:
    for model in (AdminFact, AdminOwned):
        model.__table__.create(bind=SessionMaker.kw["bind"], checkfirst=True)
    return WorkflowDummy(
        db_session=db,
        users_with_roles={"admin": ["wf-user", "wf-admin"], "owner": ["wf-user", "wf-owner-testflownumberrange"], "anna": ["wf-user"]},
    )


def _start(db, users: WorkflowDummy) -> uuid.UUID:
    instance_id = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user("anna").user.id)
    db.commit()
    return instance_id


def _call(users: WorkflowDummy, user: str, route: str, client_version=1, **sent):
    client = Client() if client_version else Client(client_version=None)
    with override_get_user(client=client, user=users.user(user).user), disable_role_check(client):
        if route == "bff_admin_get_projections":
            return client.root_client.get(app.url_path_for(route))
        return client.root_client.post(app.url_path_for(route), **sent)


def _give_up(db) -> None:
    """Three failed attempts, as if the waits between them had passed."""
    _broken.append(True)
    for _ in range(3):
        service_projections.sweep(db)
        db.execute(update(DataProjectionState).where(DataProjectionState.status == "pending").values(next_attempt_at=repository_projection._now()))
        db.commit()
    _broken.clear()


def _facts(users: WorkflowDummy) -> dict:
    overview = _call(users, "admin", "bff_admin_get_projections")
    assert overview.status_code == 200
    return next(projection for projection in overview.json()["projections"] if projection["name"] == "facts")


ROUTES = [
    ("bff_admin_get_projections", {}),
    ("bff_admin_get_projection_failures", {"params": {"projection": "owned"}}),
    ("bff_admin_get_projection_runs", {"params": {"projection": "owned"}}),
    ("bff_admin_retry_projection", {"json": {"projection": "owned"}}),
    ("bff_admin_rebuild_projection", {"json": {"projection": "owned"}}),
]


def test_only_an_administrator_reaches_the_projections(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        service_projections.sync_projections(db)

        def answers(user, **options):
            return [_call(users, user, route, **sent, **options).status_code for route, sent in ROUTES]

        assert answers("admin") == [200] * len(ROUTES)
        # Owning the workflow of a projection opens nothing here.
        assert answers("owner") == [403] * len(ROUTES)
        assert answers("anna") == [403] * len(ROUTES)
        assert answers("admin", client_version=None) == [426] * len(ROUTES)


def test_the_overview_tells_how_far_each_projection_is(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        first, _ = _start(db, users), _start(db, users)
        service_projections.sync_projections(db)

        # Both instances were stored with the projection in place, so their updates are asked for.
        new = _facts(users)
        assert (new["workflow"], new["revision"], new["status"], new["rebuilt"], new["instances"], new["pending"], new["failed"], new["last_success_at"]) == (
            "TestFlowBff",
            1,
            "rebuilding",
            0,
            2,
            2,
            0,
            None,
        )

        service_projections.sweep(db)
        built = _facts(users)
        assert (built["status"], built["rebuilt"], built["pending"], built["oldest_pending_since"]) == ("up_to_date", 2, 0, None)
        assert built["rebuild_finished_at"] is not None and built["last_success_at"] is not None

        service_application.admin_cancel_workflow(db=db, user_id=users.user("admin").user.id, workflow_instance_id=first, reason="test")
        db.commit()
        behind = _facts(users)
        assert (behind["status"], behind["pending"], behind["failed"], behind["oldest_pending_since"] is not None) == ("updating", 1, 0, True)

        _give_up(db)
        given_up = _facts(users)
        assert (given_up["status"], given_up["pending"], given_up["failed"]) == ("updating", 0, 1)
        # The other projection has nothing to do with it.
        assert [projection["name"] for projection in _call(users, "admin", "bff_admin_get_projections").json()["projections"]] == ["facts", "owned"]


def test_failures_and_runs_are_listed_for_a_projection(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        kept, changed = _start(db, users), _start(db, users)
        service_projections.sync_projections(db)
        assert service_projections.sweep(db) == {"published": 2}
        # One of the two changes, and its update fails until it gives up.
        service_application.admin_cancel_workflow(db=db, user_id=users.user("admin").user.id, workflow_instance_id=changed, reason="test")
        db.commit()
        _give_up(db)

        failures = _call(users, "admin", "bff_admin_get_projection_failures", params={"projection": "facts"}).json()
        assert failures["COUNT"] == 1
        (failure,) = failures["ITEMS"]
        assert (failure["workflow_instance_id"], failure["attempts"], failure["error"]) == (str(changed), 3, "RuntimeError: no fact today")
        # What is published describes the instance as it was before the change.
        assert failure["processed_revision"] < failure["requested_revision"]

        runs = _call(users, "admin", "bff_admin_get_projection_runs", params={"projection": "facts"}).json()
        # The newest first: the three failures, before them the two that were published.
        assert [(run["outcome"], run["workflow_instance_id"]) for run in runs["ITEMS"][:3]] == [("failed", str(changed))] * 3
        assert {(run["outcome"], run["workflow_instance_id"]) for run in runs["ITEMS"][3:]} == {("published", str(kept)), ("published", str(changed))}
        assert "RuntimeError: no fact today" in runs["ITEMS"][0]["detail"]
        only_published = _call(users, "admin", "bff_admin_get_projection_runs", params={"projection": "facts", "f_outcome": "published"}).json()
        assert only_published["COUNT"] == 2

        assert _call(users, "admin", "bff_admin_get_projection_failures", params={"projection": "owned"}).json()["COUNT"] == 0
        assert _call(users, "admin", "bff_admin_get_projection_runs", params={"projection": "missing"}).status_code == 404


def test_a_retry_gives_failed_updates_their_attempts_back(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        first, second = _start(db, users), _start(db, users)
        service_projections.sync_projections(db)
        _give_up(db)
        assert _facts(users)["failed"] == 2

        one = _call(users, "admin", "bff_admin_retry_projection", json={"projection": "facts", "workflow_instance_id": str(first)})
        assert (one.status_code, one.json()) == (200, {"retried": 1})
        with SessionMaker() as session:
            again, still = session.get(DataProjectionState, (first, "facts")), session.get(DataProjectionState, (second, "facts"))
            assert ((again.status, again.attempts), still.status) == (("pending", 0), "failed")

        assert _call(users, "admin", "bff_admin_retry_projection", json={"projection": "facts"}).json() == {"retried": 1}
        # Nothing is left to retry.
        assert _call(users, "admin", "bff_admin_retry_projection", json={"projection": "facts"}).json() == {"retried": 0}

        assert service_projections.sweep(db) == {"published": 2}
        assert (_facts(users)["status"], _facts(users)["failed"]) == ("up_to_date", 0)
        assert _call(users, "admin", "bff_admin_retry_projection", json={"projection": "missing"}).status_code == 404


def test_one_retry_takes_every_failed_update_of_a_projection(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instances = [_start(db, users), _start(db, users)]
        service_projections.sync_projections(db)
        _give_up(db)
        assert _facts(users)["failed"] == 2

        every = _call(users, "admin", "bff_admin_retry_projection", json={"projection": "facts"})
        assert (every.status_code, every.json()) == (200, {"retried": 2})
        with SessionMaker() as session:
            assert [session.get(DataProjectionState, (instance_id, "facts")).status for instance_id in instances] == ["pending", "pending"]
        assert _call(users, "admin", "bff_admin_retry_projection", json={"projection": "facts"}).json() == {"retried": 0}


def test_a_rebuild_is_requested_once_while_it_runs(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _start(db, users)
        service_projections.sync_projections(db)
        service_projections.sweep(db)
        assert _facts(users)["status"] == "up_to_date"

        started = _call(users, "admin", "bff_admin_rebuild_projection", json={"projection": "facts"})
        assert (started.status_code, started.json()) == (200, {"started": True})
        with SessionMaker() as session:
            known = session.get(DataProjection, "facts")
            assert (known.rebuild_finished_at, known.rebuild_position) == (None, None)
        # Asking again while it runs merges with the rebuild that is under way.
        assert _call(users, "admin", "bff_admin_rebuild_projection", json={"projection": "facts"}).json() == {"started": False}
        assert _facts(users)["status"] == "rebuilding"

        assert service_projections.sweep(db) == {"published": 1}
        assert _facts(users)["status"] == "up_to_date"
        assert _call(users, "admin", "bff_admin_rebuild_projection", json={"projection": "missing"}).status_code == 404
