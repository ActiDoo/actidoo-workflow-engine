# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Starting workflows from a page: from a record of a table, and with a button."""

import json
import uuid

import pytest
from sqlalchemy import column, func, literal, select

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.fastapi import app
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.wf import service_application, service_workflow
from actidoo_wfe.wf.exceptions import DataSourceResourceError
from actidoo_wfe.wf.models import workflow_view_instances
from actidoo_wfe.wf.service_data_sources import ActionDef, FieldDef, register_data_source
from actidoo_wfe.wf.service_pages import register_page
from actidoo_wfe.wf.tests.helpers.client import Client
from actidoo_wfe.wf.tests.helpers.overrides import disable_role_check, override_get_user
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

NOT_FOUND = (404, {"detail": "Not found"})


@pytest.fixture(autouse=True)
def _registrations(isolated_page_registry, isolated_data_source_registry, isolated_catalogs):
    """The instances a user started. A running one offers a follow-up; one offers a workflow only editors may start."""

    @register_data_source(
        name="my_instances",
        workflows=["TestFlowBff"],
        key="id",
        fields=[FieldDef("title"), FieldDef("status")],
        actions=[
            ActionDef(key="follow_up", label="Follow up", target="TestFlow_SelectOne", row_filter=lambda query, db, user: query.where(column("status") == "running")),
            ActionDef(key="expense", label="Enter expense", target="TestFlowDemoExpenseCreate"),
        ],
    )
    def my_instances(src, user):
        view = src.workflow_instances
        return select(view.c.id, view.c.title, view.c.status).where(view.c.created_by_id == user.id)

    register_data_source(name="other_instances", workflows=["TestFlowBff"], key="id", fields=[], actions=[ActionDef(key="follow_up", label="Follow up", target="TestFlow_SelectOne")])(
        lambda src, user: select(src.workflow_instances.c.id)
    )

    @register_page(name="overview", roles=["sales"], sources=["my_instances"])
    def overview(page):
        page.table("instances", source="my_instances")
        page.start_workflow("TestFlowBff")
        page.start_workflow("TestFlowDemoExpenseCreate", label="New expense")


def _users(db) -> WorkflowDummy:
    return WorkflowDummy(
        db_session=db,
        users_with_roles={"anna": ["wf-user", "sales"], "ben": ["wf-user", "sales"], "carl": ["wf-user"], "eve": ["wf-user", "sales", "demo-editor"], "admin": ["wf-admin"]},
    )


def _start(db, users: WorkflowDummy, user: str) -> uuid.UUID:
    instance_id = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user(user).user.id)
    db.commit()
    return instance_id


def _act(users: WorkflowDummy, user: str, key, action="follow_up", page="overview", source="my_instances", client_version=1, params=None):
    client = Client() if client_version else Client(client_version=None)
    with override_get_user(client=client, user=users.user(user).user), disable_role_check(client):
        return client.root_client.post(
            app.url_path_for("pages_start_record_action", page_name=page, source_name=source, action=action),
            json={"key": str(key)},
            params={"params": json.dumps(params)} if params is not None else {},
        )


def _workflow_of(instance_id: str) -> tuple:
    """The workflow and the user of an instance, read in a session of its own: the request committed it."""
    view = workflow_view_instances
    with SessionMaker() as session:
        return tuple(session.execute(select(view.c.workflow_name, view.c.created_by_id).where(view.c.id == uuid.UUID(instance_id))).one())


# --- From a record ---------------------------------------------------------


def test_an_action_accepts_a_record_key_with_path_separators(db_engine_ctx):
    @register_data_source(name="invoices", workflows=["TestFlowBff"], key="number", fields=[], actions=[ActionDef(key="follow_up", label="Follow up", target="TestFlow_SelectOne")])
    def invoices(src, user):
        view = src.workflow_instances
        return select(literal("INV/42").label("number")).where(view.c.created_by_id == user.id)

    @register_page(name="billing", roles=["sales"], sources=["invoices"])
    def billing(page):
        page.table("invoices", source="invoices")

    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _start(db, users, "anna")
        response = _act(users, "anna", "INV/42", page="billing", source="invoices")
        assert response.status_code == 200
        assert _workflow_of(response.json()["workflow_instance_id"])[0] == "TestFlow_SelectOne"
        assert _act(users, "ben", "INV/42", page="billing", source="invoices").status_code == 404


def test_a_key_that_several_records_share_offers_and_starts_nothing(db_engine_ctx):
    # A defective source: it delivers every instance twice, and only one of the two offers the action.
    @register_data_source(
        name="doubled",
        workflows=["TestFlowBff"],
        key="id",
        fields=[FieldDef("status")],
        actions=[ActionDef(key="follow_up", label="Follow up", target="TestFlow_SelectOne", row_filter=lambda query, db, user: query.where(column("status") == "running"))],
    )
    def doubled(src, user):
        view = src.workflow_instances
        return select(view.c.id, literal("archived").label("status")).union_all(select(view.c.id, view.c.status))

    @register_page(name="twice", roles=["sales"], sources=["doubled"])
    def twice(page):
        page.table("instances", source="doubled")

    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users, "anna")

        shown = render_page(db, "twice", users.user("anna").user.id).records("instances").ITEMS
        assert [(record.key, record.actions) for record in shown] == [(str(instance_id), [])] * 2
        with pytest.raises(DataSourceResourceError):
            _act(users, "anna", instance_id, page="twice", source="doubled")
        with SessionMaker() as session:
            assert session.scalar(select(func.count()).select_from(workflow_view_instances).where(workflow_view_instances.c.workflow_name == "TestFlow_SelectOne")) == 0


def test_a_record_starts_the_follow_up_workflow_it_offers(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users, "anna")

        # The expense workflow is for editors only, so anna's record does not offer it.
        records = render_page(db, "overview", users.user("anna").user.id).records("instances")
        assert [(action.key, action.label) for action in records.ITEMS[0].actions] == [("follow_up", "Follow up")]

        response = _act(users, "anna", instance_id)

        assert response.status_code == 200
        assert _workflow_of(response.json()["workflow_instance_id"]) == ("TestFlow_SelectOne", users.user("anna").user.id)


def test_an_action_is_not_found_unless_page_source_and_record_all_allow_it(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        annas = _start(db, users, "anna")
        cancelled = _start(db, users, "anna")
        service_application.admin_cancel_workflow(db=db, user_id=users.user("admin").user.id, workflow_instance_id=cancelled, reason="test")
        db.commit()

        answers = [
            # carl has no role of the page; ben does not get anna's record.
            _act(users, "carl", annas),
            _act(users, "ben", annas),
            # A source the page does not name, a page that does not exist.
            _act(users, "anna", annas, source="other_instances"),
            _act(users, "anna", annas, page="missing"),
            # No such record, no such action, and an action that this record does not offer.
            _act(users, "anna", uuid.uuid4()),
            _act(users, "anna", annas, action="missing"),
            _act(users, "anna", cancelled),
        ]

        assert [(answer.status_code, answer.json()) for answer in answers] == [NOT_FOUND] * len(answers)
        # Nothing was started on the way.
        with SessionMaker() as session:
            assert session.scalar(select(workflow_view_instances.c.id).where(workflow_view_instances.c.workflow_name == "TestFlow_SelectOne")) is None


def test_the_target_workflow_decides_who_may_start_it(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        annas = _start(db, users, "anna")
        eves = _start(db, users, "eve")

        # Only editors may start the workflow behind the action.
        refused = _act(users, "anna", annas, action="expense")
        assert refused.status_code == 403

        started = _act(users, "eve", eves, action="expense")
        assert started.status_code == 200
        assert _workflow_of(started.json()["workflow_instance_id"])[0] == "TestFlowDemoExpenseCreate"


def test_a_deactivated_workflow_is_neither_offered_nor_started(db_engine_ctx, monkeypatch):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users, "anna")
        # A test run counts every workflow as activated; here only the WORKFLOWS setting does.
        monkeypatch.setattr(service_workflow, "in_test", lambda: False)
        monkeypatch.setattr(service_workflow.settings, "workflows", ["TestFlowBff"])

        records = render_page(db, "overview", users.user("anna").user.id).records("instances")
        assert records.ITEMS[0].actions == []

        assert _act(users, "anna", instance_id).status_code == 403
        with SessionMaker() as session:
            assert session.scalar(select(workflow_view_instances.c.id).where(workflow_view_instances.c.workflow_name == "TestFlow_SelectOne")) is None


def test_an_action_needs_the_client_version_and_wellformed_parameters(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = _start(db, users, "anna")

        assert _act(users, "anna", instance_id, client_version=None).status_code == 426
        # The source takes no parameters, so it refuses one.
        assert _act(users, "anna", instance_id, params={"status": "x"}).status_code == 422


# --- With a button ---------------------------------------------------------


def test_a_start_button_appears_for_who_may_start_the_workflow(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        def buttons(user):
            page = render_page(db, "overview", users.user(user).user.id)
            return [(block.workflow, block.label) for block in page.blocks if block.type == "start_workflow"]

        # Without a label the button carries the title of the workflow.
        assert buttons("anna") == [("TestFlowBff", "Test Flow BFF")]
        assert buttons("eve") == [("TestFlowBff", "Test Flow BFF"), ("TestFlowDemoExpenseCreate", "New expense")]
