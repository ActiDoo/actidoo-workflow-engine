# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Areas: the menu that extensions fill, and what each user finds in it."""

import pytest
from babel.messages.catalog import Catalog
from babel.messages.pofile import write_po
from sqlalchemy import select

from actidoo_wfe import i18n
from actidoo_wfe.database import SessionLocal
from actidoo_wfe.fastapi import app
from actidoo_wfe.venusian_scan import scan_modules
from actidoo_wfe.wf import service_application, service_pages
from actidoo_wfe.wf.cli_i18n import catalog_messages
from actidoo_wfe.wf.models import WorkflowUser
from actidoo_wfe.wf.service_data_sources import register_data_source
from actidoo_wfe.wf.service_pages import AreaDeclaration, AreaEntry, area_registry, page_entry, register_area, register_page, workflow_start_entry
from actidoo_wfe.wf.testdata.datamodels import demo_expense_model
from actidoo_wfe.wf.tests.helpers.client import Client
from actidoo_wfe.wf.tests.helpers.demo_trip import trip
from actidoo_wfe.wf.tests.helpers.overrides import disable_role_check, override_get_user
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy


@pytest.fixture(autouse=True)
def _registrations(isolated_area_registry, isolated_page_registry, isolated_data_source_registry, isolated_data_model_registry, isolated_catalogs):
    register_page(name="orders", title="Open orders", roles=["sales"])(lambda page: None)
    register_page(name="audit", title="Audit", roles=["auditor"])(lambda page: None)


def _users(db) -> WorkflowDummy:
    return WorkflowDummy(
        db_session=db,
        users_with_roles={"anna": ["wf-user", "sales", "demo-editor"], "ben": ["wf-user", "auditor"], "carl": ["wf-user"]},
    )


def _expense(db, users: WorkflowDummy) -> None:
    """The demo data model with one record, entered by anna."""
    claim = WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user", "sales", "demo-editor"]}, workflow_name="TestFlowDemoExpenseCreate", start_user="anna")
    claim.user("anna").submit(task_data=trip("Lunch", 42.5, "Food"), workflow_instance_id=claim.workflow_instance_id)


def _areas(db, users: WorkflowDummy, user: str) -> dict:
    """The menu of the user as ``{area id: [(kind, target, label), ...]}``."""
    areas = service_application.list_areas(db=db, user_id=users.user(user).user.id)
    return {area.id: [(entry.kind, entry.target, entry.label) for entry in area.entries] for area in areas}


def _declare(module: str, area_id: str, **declared) -> None:
    """A declaration as if the module had called ``register_area``."""
    area_registry.register(
        AreaDeclaration(id=area_id, label=declared.get("label"), catalog=declared.get("catalog"), order=declared.get("order"), entries=tuple(declared.get("entries", ())), module=module),
    )


# --- What a user finds -----------------------------------------------------


def test_a_user_finds_the_entries_they_may_use(db_engine_ctx):
    scan_modules(demo_expense_model)
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _expense(db, users)
        register_area(
            "sales",
            label="Sales",
            entries=[page_entry("orders"), page_entry("audit"), workflow_start_entry("TestFlowDemoExpenseCreate"), workflow_start_entry("TestFlowBff")],
        )

        # anna has the role of the page, reads the data model and may start both workflows.
        assert _areas(db, users, "anna") == {
            "sales": [
                ("page", "orders", "Open orders"),
                ("workflow_start", "TestFlowDemoExpenseCreate", "Travel expense report"),
                ("workflow_start", "TestFlowBff", "Test Flow BFF"),
            ],
        }
        # ben has the role of the other page and may start the workflow that is open to everyone.
        assert _areas(db, users, "ben") == {"sales": [("page", "audit", "Audit"), ("workflow_start", "TestFlowBff", "Test Flow BFF")]}


def test_an_area_names_the_workflows_it_is_about(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        register_data_source(name="claims", workflows=["TestFlowDemoExpenseCreate", "TestFlowBff"], key="id", fields=[])(lambda src, user: select(src.workflow_instances.c.id))
        register_data_source(name="changes", workflows=["TestFlowDemoExpenseChange"], key="id", fields=[])(lambda src, user: select(src.workflow_instances.c.id))
        register_page(name="claims", roles=["sales"], sources=["claims"])(lambda page: None)
        register_page(name="changes", roles=["auditor"], sources=["changes"])(lambda page: None)
        register_area("sales", label="Sales", entries=[page_entry("orders"), page_entry("audit"), workflow_start_entry("TestFlowBff"), page_entry("claims"), page_entry("changes")])
        register_area("plain", label="Plain", entries=[page_entry("orders"), page_entry("audit")])

        def workflows(user):
            return {area.id: area.workflows for area in service_application.list_areas(db=db, user_id=users.user(user).user.id)}

        # What the area starts and what the sources of anna's pages read, each once.
        assert workflows("anna") == {"sales": ["TestFlowBff", "TestFlowDemoExpenseCreate"], "plain": []}
        # ben opens the other page.
        assert workflows("ben") == {"sales": ["TestFlowBff", "TestFlowDemoExpenseChange"], "plain": []}


def test_an_area_without_an_entry_for_the_user_is_left_out(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        register_area("sales", label="Sales", entries=[page_entry("orders")])
        register_area("control", label="Control", entries=[page_entry("audit")])

        assert list(_areas(db, users, "anna")) == ["sales"]
        assert list(_areas(db, users, "ben")) == ["control"]
        assert _areas(db, users, "carl") == {}


def test_a_published_model_creates_no_menu_entry(db_engine_ctx):
    scan_modules(demo_expense_model)
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _expense(db, users)

        assert _areas(db, users, "anna") == {}
        register_area("sales", label="Sales", entries=[page_entry("orders")])
        assert _areas(db, users, "anna") == {"sales": [("page", "orders", "Open orders")]}


def test_an_entry_can_carry_a_label_of_its_own(db_engine_ctx, tmp_path):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        po = tmp_path / "locales" / "de" / "LC_MESSAGES" / "sales.po"
        po.parent.mkdir(parents=True)
        catalog = Catalog(locale="de")
        for msgid, msgstr in {"Sales": "Vertrieb", "All orders": "Alle Aufträge"}.items():
            catalog.add(id=msgid, string=msgstr)
        with open(po, "wb") as f:
            write_po(f, catalog)
        i18n.register_catalog("sales", tmp_path)
        register_area("sales", label="Sales", catalog="sales", entries=[page_entry("orders", label="All orders"), workflow_start_entry("TestFlowBff")])
        db.get(WorkflowUser, users.user("anna").user.id).locale = "de-DE"
        db.commit()

        (area,) = service_application.list_areas(db=db, user_id=users.user("anna").user.id)

        assert area.label == "Vertrieb"
        assert [entry.label for entry in area.entries] == ["Alle Aufträge", "Test Flow BFF"]


def test_areas_with_an_order_come_first_and_the_rest_follow_by_name(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        for area_id, label, order in (("zeta", "Zeta", None), ("late", "Late", 20), ("alpha", "Alpha", None), ("early", "Early", 10)):
            register_area(area_id, label=label, order=order, entries=[page_entry("orders")])

        assert list(_areas(db, users, "anna")) == ["early", "late", "alpha", "zeta"]


# --- Merging ---------------------------------------------------------------


def test_declarations_of_one_area_add_up(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _declare("b.extension", "sales", entries=[AreaEntry("workflow_start", "TestFlowBff"), AreaEntry("page", "orders")])
        _declare("a.extension", "sales", label="Sales", order=5, entries=[AreaEntry("page", "orders")])

        (area,) = area_registry.areas()

        assert (area.label, area.order) == ("Sales", 5)
        # The entries of the module that sorts first come first; an entry named twice appears once.
        assert [entry.target for entry in area.entries] == ["orders", "TestFlowBff"]
        assert area_registry.disagreements() == []
        assert _areas(db, users, "anna") == {"sales": [("page", "orders", "Open orders"), ("workflow_start", "TestFlowBff", "Test Flow BFF")]}


def test_an_entry_is_translated_with_the_catalog_of_its_own_declaration(db_engine_ctx, tmp_path):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        for name, messages in {"sales": {"Sales": "Vertrieb", "All orders": "Alle Aufträge"}, "stock": {"Reorder": "Nachbestellen"}}.items():
            po = tmp_path / "locales" / "de" / "LC_MESSAGES" / f"{name}.po"
            po.parent.mkdir(parents=True, exist_ok=True)
            catalog = Catalog(locale="de")
            for msgid, msgstr in messages.items():
                catalog.add(id=msgid, string=msgstr)
            with open(po, "wb") as f:
                write_po(f, catalog)
            i18n.register_catalog(name, tmp_path)
        _declare("a.extension", "sales", label="Sales", catalog="sales", entries=[page_entry("orders", label="All orders")])
        # Another extension adds an entry to the area and labels it from its own catalog.
        _declare("b.extension", "sales", catalog="stock", entries=[workflow_start_entry("TestFlowBff", label="Reorder")])
        db.get(WorkflowUser, users.user("anna").user.id).locale = "de-DE"
        db.commit()

        (area,) = service_application.list_areas(db=db, user_id=users.user("anna").user.id)

        assert area.label == "Vertrieb"
        assert [entry.label for entry in area.entries] == ["Alle Aufträge", "Nachbestellen"]


def test_where_declarations_disagree_the_first_module_wins_and_a_warning_names_both():
    _declare("b.extension", "sales", label="Selling", order=1)
    _declare("a.extension", "sales", label="Sales", order=5)
    _declare("c.extension", "sales", label="Sales")

    (area,) = area_registry.areas()

    assert (area.label, area.order) == ("Sales", 5)
    assert area_registry.disagreements() == [
        "Area 'sales': b.extension declares the label 'Selling', a.extension declares 'Sales'. Using the one of a.extension.",
        "Area 'sales': b.extension declares the order 1, a.extension declares 5. Using the one of a.extension.",
    ]


def test_an_area_is_declared_by_the_module_that_calls():
    register_area("sales", label="Sales")
    # Importing a module again declares the same thing twice.
    register_area("sales", label="Sales")

    (declaration,) = area_registry.declarations()
    assert declaration.module == __name__

    with pytest.raises(ValueError, match="starts with a lowercase letter"):
        register_area("Sales Area")


def test_a_catalog_is_told_the_labels_of_the_areas_that_name_it():
    register_area("sales", label="Sales", catalog="sales", entries=[page_entry("orders", label="All orders"), page_entry("audit")])
    register_area("control", label="Control", catalog="control")

    assert [message for message in catalog_messages("sales") if message] == ["Sales", "All orders"]


# --- Start and BFF ---------------------------------------------------------


def test_what_an_area_names_is_checked_once_everything_is_registered(tmp_path):
    scan_modules(demo_expense_model)
    i18n.register_catalog("known", tmp_path)
    register_area("fine", catalog="known", entries=[page_entry("orders"), workflow_start_entry("TestFlowBff")])
    _declare(
        "acme.menu",
        "broken",
        catalog="nowhere",
        # The kind of the last entry is no longer offered; it names an existing workflow.
        entries=[AreaEntry("page", "missing"), AreaEntry("workflow_start", "NoSuchWorkflow"), AreaEntry("data_model", "TestFlowBff")],
    )

    assert service_pages.validate_pages() == [
        "Area 'broken' (acme.menu) has an entry for the unknown page 'missing'.",
        "Area 'broken' (acme.menu) has an entry for the unknown workflow start 'NoSuchWorkflow'.",
        "Area 'broken' (acme.menu) has an entry of the unknown kind 'data_model'.",
        "Area 'broken' (acme.menu) names the unknown catalog 'nowhere'.",
    ]


def test_the_bff_serves_the_menu_of_the_user(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        register_area("sales", label="Sales", entries=[page_entry("orders")])

        def menu(user, client_version=1):
            client = Client() if client_version else Client(client_version=None)
            with override_get_user(client=client, user=users.user(user).user), disable_role_check(client):
                return client.root_client.get(app.url_path_for("pages_list_areas"))

        assert menu("anna").json() == [{"id": "sales", "label": "Sales", "entries": [{"kind": "page", "target": "orders", "label": "Open orders"}], "workflows": []}]
        assert menu("carl").json() == []
        assert menu("anna", client_version=None).status_code == 426
