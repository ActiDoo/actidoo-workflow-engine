# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Key figures and charts on a page, and the aggregates they fetch."""

import json
import uuid

import pytest
from sqlalchemy import select

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.fastapi import app
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.service_data_sources import FieldDef, register_data_source
from actidoo_wfe.wf.service_pages import register_page
from actidoo_wfe.wf.tests.helpers.client import Client
from actidoo_wfe.wf.tests.helpers.overrides import disable_role_check, override_get_user
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

NOT_FOUND = (404, {"detail": "Not found"})


@pytest.fixture(autouse=True)
def _registrations(isolated_page_registry, isolated_data_source_registry, isolated_catalogs):
    """The instances a user started, and a page that counts them."""

    @register_data_source(name="my_instances", workflows=["TestFlowBff"], key="id", fields=[FieldDef("status"), FieldDef("created_at"), FieldDef("revision")])
    def my_instances(src, user, *, status: str | None = None):
        view = src.workflow_instances
        query = select(view.c.id, view.c.status, view.c.created_at, view.c.revision).where(view.c.created_by_id == user.id)
        return query if status is None else query.where(view.c.status == status)

    register_data_source(name="other_instances", workflows=["TestFlowBff"], key="id", fields=[])(lambda src, user: select(src.workflow_instances.c.id))

    @register_page(name="numbers", roles=["sales"], sources=["my_instances"])
    def numbers(page):
        page.key_figure(label="Running", source="my_instances", params={"status": "running"})
        page.key_figure(label="Times stored", source="my_instances", measure="sum", field="revision")
        page.chart(title="By status", source="my_instances", group_by="status")
        page.chart(title="Per month", source="my_instances", group_by="created_at", bucket="month", kind="line")


def _users(db) -> WorkflowDummy:
    return WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user", "sales"], "ben": ["wf-user", "sales"], "carl": ["wf-user"], "admin": ["wf-admin"]})


def _start(db, users: WorkflowDummy, user: str, cancelled=False) -> uuid.UUID:
    instance_id = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user(user).user.id)
    if cancelled:
        service_application.admin_cancel_workflow(db=db, user_id=users.user("admin").user.id, workflow_instance_id=instance_id, reason="test")
    db.commit()
    return instance_id


def _get(users: WorkflowDummy, user: str, page="numbers", source="my_instances", client_version=1, **query):
    client = Client() if client_version else Client(client_version=None)
    with override_get_user(client=client, user=users.user(user).user), disable_role_check(client):
        return client.root_client.get(app.url_path_for("pages_get_aggregate", page_name=page, source_name=source), params=query)


def test_a_key_figure_and_a_chart_name_the_aggregate_they_show(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        running, stored, by_status, per_month = render_page(db, "numbers", users.user("anna").user.id).blocks

        assert running.model_dump() == {"type": "key_figure", "label": "Running", "source": "my_instances", "params": {"status": "running"}, "measure": "count", "field": None}
        assert (stored.measure, stored.field) == ("sum", "revision")
        assert by_status.model_dump() == {
            "type": "chart",
            "title": "By status",
            "kind": "bar",
            "source": "my_instances",
            "params": {},
            "measure": "count",
            "field": None,
            "group_by": "status",
            "bucket": None,
        }
        assert (per_month.kind, per_month.group_by, per_month.bucket) == ("line", "created_at", "month")


def test_a_rendered_page_gives_what_its_figures_and_charts_show(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _start(db, users, "anna")
        _start(db, users, "anna")
        _start(db, users, "anna", cancelled=True)
        _start(db, users, "ben")

        page = render_page(db, "numbers", users.user("anna").user.id)
        running, _ = page.of_type("key_figure")
        by_status, per_month = page.of_type("chart")

        assert [group.value for group in page.aggregate(running).groups] == [2]
        assert [(group.group, group.value) for group in page.aggregate(by_status).groups] == [("running", 2), ("cancelled", 1)]
        assert [group.value for group in page.aggregate(per_month).groups] == [3]


def test_the_bff_serves_the_aggregate_of_a_declared_source(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _start(db, users, "anna")
        _start(db, users, "anna", cancelled=True)
        _start(db, users, "ben")

        # Without anything asked for it counts the records.
        count = _get(users, "anna")
        assert (count.status_code, count.json()) == (
            200,
            {"groups": [{"group": None, "value": 2}], "more": False, "value_type": "number", "value_format": None, "group_type": None, "group_values": None, "projections": []},
        )
        assert _get(users, "anna", params=json.dumps({"status": "running"})).json()["groups"] == [{"group": None, "value": 1}]
        assert _get(users, "ben", measure="count", group_by="status").json()["groups"] == [{"group": "running", "value": 1}]
        assert len(_get(users, "anna", measure="sum", field="revision", group_by="created_at", bucket="day").json()["groups"]) == 1


def test_an_aggregate_is_not_found_unless_page_and_source_allow_it(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _start(db, users, "anna")

        answers = [
            # carl has no role of the page.
            _get(users, "carl"),
            # A source the page does not name, a source and a page that do not exist.
            _get(users, "anna", source="other_instances"),
            _get(users, "anna", source="missing"),
            _get(users, "anna", page="missing"),
        ]

        assert [(answer.status_code, answer.json()) for answer in answers] == [NOT_FOUND] * len(answers)


def test_an_aggregate_needs_the_client_version_and_what_fits_the_source(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        assert _get(users, "anna", client_version=None).status_code == 426
        refused = [
            _get(users, "anna", measure="median"),
            _get(users, "anna", measure="sum", field="status"),
            # The query delivers the id, but the source declares no field for it.
            _get(users, "anna", group_by="id"),
            _get(users, "anna", params=json.dumps({"state": "running"})),
            _get(users, "anna", params="[1]"),
        ]
        assert [answer.status_code for answer in refused] == [422] * len(refused)
