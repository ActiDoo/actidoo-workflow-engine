# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

import datetime
import json
import uuid

import pytest
from babel.messages.catalog import Catalog
from babel.messages.pofile import write_po
from sqlalchemy import select

from actidoo_wfe import i18n
from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.fastapi import app
from actidoo_wfe.helpers.time import dt_now_naive
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.wf import service_application, service_pages, service_user
from actidoo_wfe.wf.cli_i18n import catalog_messages
from actidoo_wfe.wf.exceptions import PageDefinitionError
from actidoo_wfe.wf.models import WorkflowUser
from actidoo_wfe.wf.service_data_sources import FieldDef, register_data_source
from actidoo_wfe.wf.service_pages import Selection, course, page_registry, register_page
from actidoo_wfe.wf.tests.helpers.client import Client
from actidoo_wfe.wf.tests.helpers.overrides import disable_role_check, override_get_user
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy
from actidoo_wfe.wf.types import TimelineItem

FORM1_DATA = {"required_text": "valid text", "short_code": "abc", "trigger_error": False}


@pytest.fixture(autouse=True)
def _own_registrations(isolated_page_registry, isolated_area_registry, isolated_data_source_registry, isolated_catalogs):
    pass


def _register_source(name="my_instances"):
    """The instances of TestFlowBff that the user started."""

    @register_data_source(
        name=name,
        workflows=["TestFlowBff"],
        key="id",
        instance_key="id",
        fields=[FieldDef("title", label="Title"), FieldDef("status", label="Status"), FieldDef("created_at", label="Created")],
    )
    def my_instances(src, user, *, status: str | None = None):
        view = src.workflow_instances
        query = select(view.c.id, view.c.title, view.c.status, view.c.created_at).where(view.c.created_by_id == user.id)
        if status is not None:
            query = query.where(view.c.status == status)
        return query


def _register_overview(roles=("sales",), **options):
    """A page with a status input, a table of the user's instances and the course of the selected one."""

    @register_page(name="overview", roles=list(roles), sources=["my_instances"], **options)
    def overview(page):
        status = page.select("status", label="Status", options=[("", "All"), ("running", "Running"), ("cancelled", "Cancelled")])
        params = {"status": status or None}
        selected = page.table("instances", source="my_instances", params=params, columns=["title", "status"], selectable=True, page_size=10, sort="created_at.desc")
        course(page, selected, title="Course")


def _users(db) -> WorkflowDummy:
    return WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user", "sales"], "ben": ["wf-user", "sales"], "carl": ["wf-user"], "admin": ["wf-admin"]})


def _start(db, users: WorkflowDummy, user: str) -> uuid.UUID:
    instance_id = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user(user).user.id)
    db.commit()
    return instance_id


def _render(db, users: WorkflowDummy, user: str, page="overview", **values):
    return render_page(db, page, users.user(user).user.id, **values)


def _get(users: WorkflowDummy, user: str, route: str, query=None, **path):
    client = Client()
    with override_get_user(client=client, user=users.user(user).user), disable_role_check(client):
        return client.root_client.get(app.url_path_for(route, **path), params=query or {})


# --- Rendering -------------------------------------------------------------


def test_a_page_is_rendered_as_the_blocks_its_function_called(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        _register_overview(title="My workflows")

        page = _render(db, users, "anna")

        assert (page.response.name, page.response.title) == ("overview", "My workflows")
        status, instances = page.blocks
        assert status.model_dump() == {
            "type": "select",
            "key": "status",
            "label": "Status",
            "options": [{"value": "", "label": "All"}, {"value": "running", "label": "Running"}, {"value": "cancelled", "label": "Cancelled"}],
            "value": "",
        }
        assert instances.model_dump() == {
            "type": "table",
            "key": "instances",
            "title": None,
            "source": "my_instances",
            "params": {"status": None},
            "columns": ["title", "status"],
            "selectable": True,
            "search": True,
            "page_size": 10,
            "sort": "created_at.desc",
            "selected": None,
            "export": False,
        }


def test_an_input_takes_its_value_from_the_address_of_the_page(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        _register_overview()

        chosen = _render(db, users, "anna", status="running")
        assert (chosen.blocks[0].value, chosen.blocks[1].params) == ("running", {"status": "running"})

        # What is no option counts as not chosen.
        unknown = _render(db, users, "anna", status="deleted")
        assert (unknown.blocks[0].value, unknown.blocks[1].params) == ("", {"status": None})


def test_a_select_starts_with_its_default_or_its_first_option(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        returned = {}

        @register_page(name="inputs", roles=["sales"])
        def inputs(page):
            returned["first"] = page.select("first", label="First", options=["a", "b"])
            returned["preset"] = page.select("preset", label="Preset", options=["a", "b"], default="b")

        first, preset = _render(db, users, "anna", page="inputs").blocks

        assert returned == {"first": "a", "preset": "b"}
        assert (first.value, preset.value) == ("a", "b")
        assert first.options[0].model_dump() == {"value": "a", "label": "a"}


def test_a_text_input_returns_what_was_entered(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        returned = {}

        @register_page(name="search", roles=["sales"])
        def search(page):
            returned["name"] = page.text("name", label="Name")
            returned["city"] = page.text("city", label="City", default="Berlin", max_length=10)

        name, city = _render(db, users, "anna", page="search").blocks
        assert returned == {"name": "", "city": "Berlin"}
        assert (name.model_dump(), city.value) == ({"type": "text", "key": "name", "label": "Name", "value": "", "max_length": 200}, "Berlin")

        _render(db, users, "anna", page="search", name="Ada", city="")
        assert returned == {"name": "Ada", "city": ""}

        # A text that is too long counts as not entered.
        _render(db, users, "anna", page="search", city="Llanfairpwllgwyngyll")
        assert returned["city"] == "Berlin"


def test_a_date_input_returns_the_day_that_was_chosen(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        returned = {}
        new_year = datetime.date(2026, 1, 1)

        @register_page(name="period", roles=["sales"])
        def period(page):
            returned["since"] = page.date("since", label="Since")
            returned["until"] = page.date("until", label="Until", default=new_year)

        since, until = _render(db, users, "anna", page="period").blocks
        assert returned == {"since": None, "until": new_year}
        assert (since.model_dump(mode="json"), until.model_dump(mode="json")["value"]) == ({"type": "date", "key": "since", "label": "Since", "value": None}, "2026-01-01")

        _render(db, users, "anna", page="period", since="2026-03-15", until="")
        assert returned == {"since": datetime.date(2026, 3, 15), "until": None}

        # What is no day counts as not chosen.
        _render(db, users, "anna", page="period", since="15.03.2026", until="2026-02-30")
        assert returned == {"since": None, "until": new_year}


def test_a_checkbox_returns_whether_it_is_on(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        returned = {}

        @register_page(name="filters", roles=["sales"])
        def filters(page):
            returned["mine"] = page.checkbox("mine", label="Only mine")
            returned["open"] = page.checkbox("open", label="Only open", default=True)

        mine, still_open = _render(db, users, "anna", page="filters").blocks
        assert returned == {"mine": False, "open": True}
        assert (mine.model_dump(), still_open.value) == ({"type": "checkbox", "key": "mine", "label": "Only mine", "value": False}, True)

        _render(db, users, "anna", page="filters", mine="true", open="false")
        assert returned == {"mine": True, "open": False}

        # What is neither counts as not chosen.
        _render(db, users, "anna", page="filters", mine="yes", open="")
        assert returned == {"mine": False, "open": True}


def test_a_table_returns_the_selected_record_only_if_the_source_delivers_it(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        _register_overview()
        annas = _start(db, users, "anna")
        bens = _start(db, users, "ben")

        assert _render(db, users, "anna", instances=str(annas)).blocks[1].selected == str(annas)
        # Someone else's record, a record outside the chosen status and a made-up key.
        assert _render(db, users, "anna", instances=str(bens)).blocks[1].selected is None
        assert _render(db, users, "anna", instances=str(annas), status="cancelled").blocks[1].selected is None
        assert _render(db, users, "anna", instances="no-key").blocks[1].selected is None


def test_the_course_of_the_selected_instance_is_shown(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        _register_overview()
        annas = _start(db, users, "anna")
        users.user("anna").submit(task_data=FORM1_DATA, workflow_instance_id=annas)
        bens = _start(db, users, "ben")

        timeline = _render(db, users, "anna", instances=str(annas)).blocks[2]

        assert (timeline.type, timeline.title) == ("timeline", "Course")
        form1, form2 = timeline.items
        full_name = db.scalar(select(WorkflowUser.full_name).where(WorkflowUser.id == users.user("anna").user.id))
        assert (form1.title, form1.subtitle, form1.state, form1.person) == ("Form 1", "Init Lane", "completed", full_name)
        assert form1.at is not None and form1.until is not None
        assert (form2.title, form2.state, form2.until) == ("Form 2", "ready", None)

        # Nothing without a selection, and nothing for an instance the source does not deliver.
        assert len(_render(db, users, "anna").blocks) == 2
        assert len(_render(db, users, "anna", instances=str(bens)).blocks) == 2


def test_the_course_names_the_delegate_and_the_person_acted_for(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        _register_overview()
        anna, ben = users.user("anna").user, users.user("ben").user
        annas = _start(db, users, "anna")
        service_user.set_user_delegations(db=db, principal_user_id=anna.id, delegations=[(ben.id, dt_now_naive() + datetime.timedelta(days=1))])
        (task,) = service_application.get_usertasks_for_user_id(db=db, user_id=ben.id, workflow_instance_id=annas, state="ready")

        def steps() -> list[tuple]:
            return [(item.state, item.person, item.on_behalf_of) for item in _render(db, users, "anna", instances=str(annas)).blocks[2].items]

        assert steps() == [("ready", anna.full_name, None)]

        # Ben takes the task over for anna, then completes it in her name.
        service_application.assign_task_to_me(db=db, user_id=ben.id, task_id=task.id)
        db.commit()
        assert steps() == [("ready", ben.full_name, anna.full_name)]

        service_application.submit_task_data(db=db, user_id=ben.id, task_id=task.id, task_data=FORM1_DATA, delegate_comment="anna is away")
        db.commit()
        form1, form2 = steps()
        assert form1 == ("completed", ben.full_name, anna.full_name)
        # Nobody took over the task that follows.
        assert form2[2] is None


def test_the_course_needs_the_source_to_deliver_the_instance(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        bens = _start(db, users, "ben")

        # A selection that no table checked.
        @register_page(name="any_course", roles=["sales"], sources=["my_instances"])
        def any_course(page):
            course(page, Selection(source="my_instances", params={}, key=str(bens), instance_id=bens))

        assert [block.type for block in _render(db, users, "ben", page="any_course").blocks] == ["timeline"]
        assert _render(db, users, "anna", page="any_course").blocks == []


def test_the_course_says_so_while_it_has_nothing_to_show(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        annas = _start(db, users, "anna")

        @register_page(name="detail", roles=["sales"], sources=["my_instances"])
        def detail(page):
            course(page, page.table("instances", source="my_instances", selectable=True), title="Course", empty="Pick an instance")

        (_, nothing) = _render(db, users, "anna", page="detail").blocks
        assert (nothing.type, nothing.title, nothing.items, nothing.empty) == ("timeline", "Course", [], "Pick an instance")
        # Someone else's instance is as little there as none.
        assert _render(db, users, "ben", page="detail", instances=str(annas)).blocks[1].empty == "Pick an instance"
        shown = _render(db, users, "anna", page="detail", instances=str(annas)).blocks[1]
        assert shown.items and shown.empty is None


def test_the_course_follows_the_instance_of_the_record_not_its_key(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        annas = _start(db, users, "anna")

        # A record is a task: its key is the id of the task, its instance the one the task belongs to.
        @register_data_source(name="my_tasks", workflows=["TestFlowBff"], key="id", instance_key="workflow_instance_id", fields=[FieldDef("title")])
        def my_tasks(src, user):
            tasks = src.user_tasks
            return select(tasks.c.id, tasks.c.workflow_instance_id, tasks.c.title).where(tasks.c.assigned_user_id == user.id)

        chosen = []

        @register_page(name="tasks", roles=["sales"], sources=["my_tasks"])
        def tasks(page):
            chosen.append(page.table("tasks", source="my_tasks", selectable=True))
            course(page, chosen[-1], title="Course")

        (task,) = render_page(db, "tasks", users.user("anna").user.id).records("tasks").ITEMS
        _, timeline = _render(db, users, "anna", page="tasks", tasks=task.key).blocks

        assert chosen[-1] == Selection(source="my_tasks", params={}, key=task.key, instance_id=annas)
        assert [item.title for item in timeline.items] == ["Form 1"]


def test_the_course_needs_a_source_that_names_the_instance_of_a_record(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        annas = _start(db, users, "anna")
        register_data_source(name="plain", workflows=["TestFlowBff"], key="id", fields=[])(lambda src, user: select(src.workflow_instances.c.id))
        register_page(name="plain", roles=["sales"], sources=["plain"])(lambda page: course(page, page.table("rows", source="plain", selectable=True)))

        assert [block.type for block in _render(db, users, "anna", page="plain").blocks] == ["table"]
        with pytest.raises(PageDefinitionError, match="the data source 'plain' names no instance_key"):
            _render(db, users, "anna", page="plain", rows=str(annas))


def test_a_table_stands_under_the_label_of_its_source(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        register_data_source(name="labelled", label="My instances", workflows=["TestFlowBff"], key="id", fields=[])(lambda src, user: select(src.workflow_instances.c.id))

        @register_page(name="titles", roles=["sales"], sources=["my_instances", "labelled"])
        def titles(page):
            page.table("by_source", source="labelled")
            page.table("own", source="labelled", title="Mine")
            page.table("none", source="labelled", title="")
            page.table("unlabelled", source="my_instances")

        assert [block.title for block in _render(db, users, "anna", page="titles").blocks] == ["My instances", "Mine", None, None]


def test_a_timeline_shows_the_given_items(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        @register_page(name="history", roles=["sales"])
        def history(page):
            page.timeline([TimelineItem(title="Ordered", person="Anna"), TimelineItem(title="Shipped", state="completed")])

        (timeline,) = _render(db, users, "anna", page="history").blocks

        assert timeline.title is None
        assert [(item.title, item.person, item.state) for item in timeline.items] == [("Ordered", "Anna", None), ("Shipped", None, "completed")]


def test_labels_come_from_the_catalog_of_the_page(db_engine_ctx, tmp_path):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        po = tmp_path / "locales" / "de" / "LC_MESSAGES" / "sales.po"
        po.parent.mkdir(parents=True)
        catalog = Catalog(locale="de")
        for msgid, msgstr in {"My workflows": "Meine Workflows", "Status": "Zustand", "All": "Alle", "Course": "Verlauf"}.items():
            catalog.add(id=msgid, string=msgstr)
        with open(po, "wb") as f:
            write_po(f, catalog)
        i18n.register_catalog("sales", tmp_path)
        _register_source()
        _register_overview(title="My workflows", catalog="sales")
        instance_id = _start(db, users, "anna")
        db.get(WorkflowUser, users.user("anna").user.id).locale = "de-DE"
        db.commit()

        page = _render(db, users, "anna", instances=str(instance_id))

        status, _, timeline = page.blocks
        assert (page.response.title, status.label, timeline.title) == ("Meine Workflows", "Zustand", "Verlauf")
        assert [option.label for option in status.options] == ["Alle", "Running", "Cancelled"]


def test_what_a_page_function_changes_is_not_kept(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        @register_page(name="meddling", roles=["sales"])
        def meddling(page):
            page.user.locale = "fr-FR"

        _render(db, users, "anna", page="meddling")
        db.commit()

        with SessionMaker() as session:
            assert session.get(WorkflowUser, users.user("anna").user.id).locale != "fr-FR"


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (lambda page: [page.select("status", label="A", options=["a"]), page.select("status", label="B", options=["b"])], "'status' is used twice"),
        (lambda page: [page.select("status", label="A", options=["a"]), page.table("status", source="my_instances")], "'status' is used twice"),
        (lambda page: page.select("Status", label="A", options=["a"]), "must start with a lowercase letter"),
        (lambda page: page.select("status.offset", label="A", options=["a"]), "must start with a lowercase letter"),
        (lambda page: page.select("status", label="A", options=[]), "needs options"),
        (lambda page: page.select("status", label="A", options=["a"], default="b"), "default must be one of them"),
        (lambda page: page.table("rows", source="undeclared"), "does not declare the data source 'undeclared'"),
        (lambda page: page.table("rows", source="my_instances", columns=["titel"]), "table 'rows' names 'titel', which is no field of the data source 'my_instances'"),
        (lambda page: page.table("rows", source="my_instances", sort="titel.asc"), "table 'rows' names 'titel', which is no field"),
        (lambda page: page.table("rows", source="my_instances", sort="title"), "sorts by a field and a direction"),
        (lambda page: page.table("rows", source="my_instances", params={"state": "running"}), "table 'rows' passes 'state', which is no parameter of the data source 'my_instances'"),
        (lambda page: page.table("rows", source="my_instances", selection_view="detail"), "only if it is selectable"),
        (lambda page: page.key_figure(label="A", source="my_instances", measure="sum", field="amount"), "key figure 'A' names 'amount', which is no field"),
        (lambda page: page.chart(source="my_instances", group_by="state"), "a chart names 'state', which is no field"),
        (lambda page: page.table("rows", source="my_instances", page_size=500), "page size between 1 and 200"),
        (lambda page: page.tabs("view", options=[]), "needs options"),
        (lambda page: page.columns(1), "at least in twos"),
        (lambda page: page.columns(2, 0), "a share of the width from 1"),
        (lambda page: page.key_figure(label="A", source="undeclared"), "does not declare the data source 'undeclared'"),
        (lambda page: page.key_figure(label="A", source="my_instances", measure="sum"), "key figure 'A': 'sum' needs the field to measure."),
        (lambda page: page.key_figure(label="A", source="my_instances", field="title"), "A count measures no field."),
        (lambda page: page.chart(source="my_instances", group_by="status", measure="median", field="title"), "a chart: The measure is count, sum or avg."),
        (lambda page: page.chart(source="my_instances", group_by="status", kind="pie"), "a chart is a 'bar' or a 'line'"),
        (lambda page: page.chart(source="my_instances", group_by="created_at", bucket="hour"), "The bucket is one of: day, week, month, year."),
        (lambda page: page.chart(source="my_instances", group_by="status", kind="line"), "a line needs a bucket"),
    ],
)
def test_a_page_that_cannot_be_rendered_stops_with_the_reason(db_engine_ctx, build, message):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        register_page(name="broken", roles=["sales"], sources=["my_instances"])(build)

        with pytest.raises(PageDefinitionError, match=message):
            _render(db, users, "anna", page="broken")


def test_a_rendered_page_gives_the_records_its_table_shows(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        _register_overview()
        running = _start(db, users, "anna")
        cancelled = _start(db, users, "anna")
        service_application.admin_cancel_workflow(db=db, user_id=users.user("admin").user.id, workflow_instance_id=cancelled, reason="test")
        db.commit()

        everything = _render(db, users, "anna")
        assert everything.block("status").value == ""
        assert {record.key for record in everything.records("instances").ITEMS} == {str(running), str(cancelled)}
        assert [record.key for record in everything.records("instances", f_status="running").ITEMS] == [str(running)]

        # The table asks with the parameters the page function gave it.
        assert [record.key for record in _render(db, users, "anna", status="cancelled").records("instances").ITEMS] == [str(cancelled)]

        with pytest.raises(KeyError, match="no block with the key 'missing'"):
            everything.block("missing")


# --- BFF -------------------------------------------------------------------


def test_the_bff_renders_a_page_with_the_values_from_the_query(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        _register_overview()
        instance_id = _start(db, users, "anna")

        response = _get(users, "anna", "pages_render_page", page_name="overview", query={"status": "running", "instances": str(instance_id), "instances.offset": "10"})

        assert response.status_code == 200
        body = response.json()
        assert [block["type"] for block in body["blocks"]] == ["select", "table", "timeline"]
        assert body["blocks"][0]["value"] == "running"
        assert body["blocks"][1]["selected"] == str(instance_id)
        assert body["blocks"][2]["items"][0]["title"] == "Form 1"


def test_the_bff_serves_the_records_of_a_declared_source(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        _register_overview()
        first = _start(db, users, "anna")
        second = _start(db, users, "anna")
        service_application.admin_cancel_workflow(db=db, user_id=users.user("admin").user.id, workflow_instance_id=second, reason="test")
        db.commit()

        def records(**query):
            response = _get(users, "anna", "pages_list_records", page_name="overview", source_name="my_instances", query=query)
            assert response.status_code == 200
            return response.json()

        everything = records()
        assert everything["COUNT"] == 2
        assert {item["key"] for item in everything["ITEMS"]} == {str(first), str(second)}
        assert [field["name"] for field in everything["model"]["fields"]] == ["title", "status", "created_at"]

        assert [item["key"] for item in records(params=json.dumps({"status": "cancelled"}))["ITEMS"]] == [str(second)]
        assert [item["key"] for item in records(f_status="running")["ITEMS"]] == [str(first)]
        paged = records(limit=1, offset=1, sort="status.asc")
        assert (paged["COUNT"], [item["key"] for item in paged["ITEMS"]]) == (2, [str(first)])


def test_unknown_and_not_allowed_give_the_same_answer(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        _register_source(name="other_instances")
        _register_overview()

        answers = [
            _get(users, "anna", "pages_render_page", page_name="missing"),
            # carl has no role of the page.
            _get(users, "carl", "pages_render_page", page_name="overview"),
            _get(users, "carl", "pages_list_records", page_name="overview", source_name="my_instances"),
            _get(users, "anna", "pages_list_records", page_name="missing", source_name="my_instances"),
            # Registered, but not declared by the page; and not registered at all.
            _get(users, "anna", "pages_list_records", page_name="overview", source_name="other_instances"),
            _get(users, "anna", "pages_list_records", page_name="overview", source_name="missing"),
        ]

        assert [(answer.status_code, answer.json()) for answer in answers] == [(404, {"detail": "Not found"})] * len(answers)
        assert _get(users, "anna", "pages_render_page", page_name="overview").status_code == 200


def test_parameters_that_do_not_fit_the_source_are_refused(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_source()
        _register_overview()

        def records(params):
            return _get(users, "anna", "pages_list_records", page_name="overview", source_name="my_instances", query={"params": params})

        wrong_type = records(json.dumps({"status": 5}))
        assert wrong_type.status_code == 422
        assert wrong_type.json()["detail"][0]["loc"] == ["status"]
        assert records(json.dumps({"unknown": "x"})).status_code == 422
        assert records("{not json").status_code == 422
        assert records(json.dumps(["status"])).status_code == 422
        assert _get(users, "anna", "pages_list_records", page_name="overview", source_name="my_instances", query={"sort": "unknown.asc"}).status_code == 422


# --- Registration ----------------------------------------------------------


def _blank(page):
    pass


@pytest.mark.parametrize(
    ("declaration", "message"),
    [
        ({"name": "My-Page", "roles": ["sales"]}, "starts with a lowercase letter"),
        ({"name": "open", "roles": []}, "name the roles"),
    ],
)
def test_an_invalid_declaration_fails_at_registration(declaration, message):
    with pytest.raises(ValueError, match=message):
        register_page(**declaration)(_blank)

    assert page_registry.all() == []


def test_a_name_belongs_to_one_function():
    register = register_page(name="taken", roles=["sales"])
    register(_blank)
    # Registering the same function again is what a re-imported module does.
    register(_blank)

    with pytest.raises(ValueError, match="already registered"):
        register(lambda page: None)


def test_a_catalog_is_told_the_texts_of_the_pages_that_name_it():
    @register_page(name="orders", title="Orders", catalog="sales", roles=["sales"], sources=["my_instances"])
    def orders(page):
        status = page.select("status", label="Status", options=[("", "All"), ("running", "Running"), "Plain"])
        selected = page.table("rows", source="my_instances", params={"status": status})
        course(page, selected, title="Course", empty="Pick one")
        # A text that is computed cannot be found.
        page.timeline([], title="History of " + status)
        if page.tabs("view", options=[("figures", "Figures")]):
            page.heading("This year")
            page.paragraph("Counted over all instances.")
            with page.expander("Details"):
                page.paragraph("Computed " + status)
            page.key_figure(label="Open", source="my_instances")
            page.chart(title="Per month", source="my_instances", group_by="created_at", bucket="month")

    register_page(name="other", title="Tasks", catalog="hr", roles=["sales"])(_blank)

    assert catalog_messages("sales") == ["Orders", "Status", "All", "Running", "Plain", "Course", "Pick one", "Figures", "This year", "Counted over all instances.", "Open", "Per month", "Details"]
    assert catalog_messages("unknown") == []


def test_what_a_page_names_is_checked_once_everything_is_registered(tmp_path):
    _register_source()
    i18n.register_catalog("known", tmp_path)
    register_page(name="known", roles=["sales"], sources=["my_instances"], catalog="known")(_blank)
    register_page(name="unknown", roles=["sales"], sources=["nothing"], catalog="nowhere")(_blank)

    assert service_pages.validate_pages() == [
        "Page 'unknown' names the unknown data source 'nothing'.",
        "Page 'unknown' names the unknown catalog 'nowhere'.",
    ]
