# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""How a page arranges its blocks: tabs, columns and headings."""

import pytest
from sqlalchemy import select

from actidoo_wfe.database import SessionLocal
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.service_data_sources import FieldDef, register_data_source
from actidoo_wfe.wf.service_pages import course, register_page
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


@pytest.fixture(autouse=True)
def _registrations(isolated_page_registry, isolated_data_source_registry, isolated_catalogs):
    @register_data_source(name="my_instances", workflows=["TestFlowBff"], key="id", instance_key="id", fields=[FieldDef("title")])
    def my_instances(src, user, *, status: str | None = None):
        view = src.workflow_instances
        query = select(view.c.id, view.c.title).where(view.c.created_by_id == user.id)
        return query if status is None else query.where(view.c.status == status)


def _users(db) -> WorkflowDummy:
    return WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user", "sales"]})


def _types(blocks) -> list[str]:
    return [block.type for block in blocks]


def test_tabs_return_the_selected_tab_whose_blocks_the_function_then_calls(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        user_id = _users(db).user("anna").user.id

        @register_page(name="tabbed", roles=["sales"], sources=["my_instances"])
        def tabbed(page):
            if page.tabs("view", options=[("figures", "Figures"), ("list", "List")]) == "figures":
                page.key_figure(label="All", source="my_instances")
            else:
                page.table("instances", source="my_instances")

        first = render_page(db, "tabbed", user_id)
        assert _types(first.blocks) == ["tabs", "key_figure"]
        assert first.block("view").model_dump() == {
            "type": "tabs",
            "key": "view",
            "options": [{"value": "figures", "label": "Figures"}, {"value": "list", "label": "List"}],
            "value": "figures",
        }

        assert _types(render_page(db, "tabbed", user_id, view="list").blocks) == ["tabs", "table"]
        # A tab the page does not have counts as not selected.
        assert render_page(db, "tabbed", user_id, view="other").block("view").value == "figures"


def test_columns_hold_the_blocks_called_while_they_are_open(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        instance_id = service_application.start_workflow(db=db, name="TestFlowBff", user_id=users.user("anna").user.id)
        db.commit()

        @register_page(name="side_by_side", roles=["sales"], sources=["my_instances"])
        def side_by_side(page):
            page.heading("Instances")
            left, right = page.columns()
            with left:
                page.key_figure(label="All", source="my_instances")
                selected = page.table("instances", source="my_instances", selectable=True)
            with right:
                course(page, selected)
            page.heading("Below")

        page = render_page(db, "side_by_side", users.user("anna").user.id, instances=str(instance_id))

        above, columns, below = page.blocks
        assert (above.model_dump(), below.text) == ({"type": "heading", "text": "Instances"}, "Below")
        assert [_types(column) for column in columns.columns] == [["key_figure", "table"], ["timeline"]]
        # Without a word about their widths, the columns are equally wide.
        assert columns.widths == [1, 1]
        # A block inside a column works as anywhere else.
        assert page.block("instances").selected == str(instance_id)
        assert [record.key for record in page.records("instances").ITEMS] == [str(instance_id)]
        assert page.aggregate(page.of_type("key_figure")[0]).groups[0].value == 1


def test_an_expander_holds_the_blocks_called_while_it_is_open(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        @register_page(name="folded", roles=["sales"], sources=["my_instances"])
        def folded(page):
            page.paragraph("Pick a status to narrow the list.")
            with page.expander("More filters"):
                status = page.select("status", label="Status", options=["", "running"])
            with page.expander("Help", expanded=True):
                page.paragraph("Ask the back office.")
            page.table("instances", source="my_instances", params={"status": status or None})

        page = render_page(db, "folded", users.user("anna").user.id, status="running")

        hint, filters, help_, table = page.blocks
        assert hint.model_dump() == {"type": "paragraph", "text": "Pick a status to narrow the list."}
        assert (filters.label, filters.expanded, _types(filters.blocks)) == ("More filters", False, ["select"])
        assert (help_.expanded, [block.text for block in help_.blocks]) == (True, ["Ask the back office."])
        # An input inside a closed section works as anywhere else.
        assert (page.block("status").value, table.params) == ("running", {"status": "running"})


def test_each_column_is_as_wide_as_its_share(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        @register_page(name="master_detail", roles=["sales"], sources=["my_instances"])
        def master_detail(page):
            table, _, notes = page.columns(3, 2, 1)
            with table:
                page.table("instances", source="my_instances")
            with notes:
                page.heading("Notes")

        (columns,) = render_page(db, "master_detail", users.user("anna").user.id).blocks

        assert columns.model_dump()["widths"] == [3, 2, 1]
        # A column that nothing was called in stays, so the others keep their place.
        assert [_types(column) for column in columns.columns] == [["table"], [], ["heading"]]
