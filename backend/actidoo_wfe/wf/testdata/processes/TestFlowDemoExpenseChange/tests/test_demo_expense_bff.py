# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Travel expense reports, item receipts, correction prefills and page permissions over HTTP."""

import base64
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from actidoo_wfe.database import SessionLocal, SessionMaker, setup_db
from actidoo_wfe.settings import settings
from actidoo_wfe.wf.models import WorkflowUser
from actidoo_wfe.wf.testdata.datamodels.demo_expense_model import DemoExpense, register_demo_expense
from actidoo_wfe.wf.testdata.demo_expenses import register_demo_claims_source, register_demo_expenses, register_demo_pages
from actidoo_wfe.wf.tests.helpers.demo_trip import create_demo_tables, trip
from actidoo_wfe.wf.tests.helpers.client import Client
from actidoo_wfe.wf.tests.helpers.overrides import disable_role_check, override_get_user
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

setup_db(settings=settings)

_PNG_BYTES = (Path(__file__).parent / "test.png").read_bytes()
_PNG_B64 = base64.b64encode(_PNG_BYTES).decode("utf-8")
_RECEIPT = {"datauri": f"data:image/png;name=receipt.png;base64,{_PNG_B64}"}


@pytest.fixture(autouse=True)
def _isolate_registries(isolated_data_model_registry, isolated_data_source_registry, isolated_page_registry, isolated_area_registry, isolated_catalogs):
    """Empty registries for this module, restored afterwards - what was
    registered at import time must survive for the rest of the session."""


def _setup(db, start_user="editor"):
    """Create the ext table, register the model, its source and the page, start the create workflow."""
    register_demo_expense()
    register_demo_expenses()
    register_demo_claims_source()
    register_demo_pages()
    create_demo_tables()
    return WorkflowDummy(
        db_session=db,
        users_with_roles={
            "editor": ["wf-user", "demo-editor"],
            "viewer": ["wf-user", "demo-viewer"],
            "outsider": ["wf-user"],
        },
        workflow_name="TestFlowDemoExpenseCreate",
        start_user=start_user,
    )


def _create_record(wf, *, user="editor", title="Lunch", amount=42.5, category="Food", with_receipt=True):
    data = trip(title, amount, category, receipt=_RECEIPT if with_receipt else None)
    wf.user(user).submit(task_data=data, workflow_instance_id=wf.workflow_instance_id)


# --- The routes of the demo page -------------------------------------------


def _url(client, route, **path):
    return client.root_client.app.url_path_for(route, page_name="demo_expense_records", source_name="demo_expenses", **path)


def _list_rows(client):
    return client.root_client.get(_url(client, "pages_list_records"))


def _head_item(client):
    """The only expense, as it is now."""
    return _list_rows(client).json()["ITEMS"][0]


def _version_chain(client, record_id):
    return client.root_client.get(_url(client, "pages_record_versions", key=record_id))


def _export_csv(client):
    return client.root_client.get(_url(client, "pages_export_records"))


def _start_edit(client, record_id):
    return client.root_client.post(_url(client, "pages_start_record_action", action="edit"), json={"key": str(record_id)})


def _drop_read_snapshot(db):
    """Release the long-lived test session's REPEATABLE READ snapshot.

    The action endpoint commits the new (change) workflow instance in its own
    request session; this test session opened its snapshot earlier and would not
    see that commit, so a later ``wf.submit`` on it 404s. Ending the read
    transaction lets the next query start a fresh snapshot. The real app is
    unaffected — every HTTP request runs in its own session.
    """
    db.commit()


# ---------------------------------------------------------------------------


def test_create_persists_row_and_typed_schema(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = _setup(db)
        _create_record(wf, title="Lunch", amount=42.5, category="Food")

        client = Client()
        with override_get_user(client=client, user=wf.user("editor").user), disable_role_check(client):
            rows = _list_rows(client).json()

        assert (rows["model"]["label"], rows["data_model"]) == ("Travel expense reports", "DemoExpense")
        by_name = {f["name"]: f for f in rows["model"]["fields"]}
        assert by_name["amount"]["type"] == "decimal" and by_name["amount"]["format"] == "currency:EUR"
        assert by_name["created_at"]["type"] == "datetime"
        assert by_name["receipt"]["type"] == "file"

        assert rows["COUNT"] == 1
        item = rows["ITEMS"][0]
        # The stable id is a fresh surrogate (not the producing workflow instance).
        assert uuid.UUID(item["key"])  # parses as a uuid
        assert item["data"]["version"] == 1
        assert item["data"]["title"] == "Lunch"
        assert item["data"]["amount"] == 42.5
        assert item["data"]["status"] == "submitted"
        assert item["data"]["trip_end"] == "2026-05-14"
        assert {a["key"] for a in item["actions"]} == {"edit"}


def test_labels_resolve_via_committed_catalog(db_engine_ctx):
    """A German user gets the labels from the catalog the source names."""
    with db_engine_ctx():
        db = SessionLocal()
        wf = _setup(db)
        _create_record(wf)

        # Switch the viewer to German — the services load the user fresh by id.
        with SessionMaker() as s, s.begin():
            user_row = s.get(WorkflowUser, wf.user("viewer").user.id)
            user_row.locale = "de-DE"

        client = Client()
        with override_get_user(client=client, user=wf.user("viewer").user), disable_role_check(client):
            rows = _list_rows(client).json()

        assert rows["model"]["label"] == "Reisekostenabrechnungen"
        by_name = {f["name"]: f for f in rows["model"]["fields"]}
        assert (by_name["title"]["label"], by_name["filed_by"]["label"], by_name["amount"]["label"], by_name["receipt"]["label"]) == ("Reisezweck", "Mitarbeiter", "Gesamtbetrag", "Beleg")


def test_the_opened_expense_and_the_export_show_every_field(db_engine_ctx):
    """Notes are available in the detail view and CSV export."""
    with db_engine_ctx():
        db = SessionLocal()
        wf = _setup(db)
        notes = "Client dinner with the whole team; itemised receipt attached."
        wf.user("editor").submit(
            task_data=trip("Dinner", 80.0, "Food",
                       description=notes, receipt=_RECEIPT),
            workflow_instance_id=wf.workflow_instance_id,
        )

        client = Client()
        with override_get_user(client=client, user=wf.user("editor").user), disable_role_check(client):
            page = client.root_client.get(client.root_client.app.url_path_for("pages_render_page", page_name="demo_expense_records")).json()
            record_id = _head_item(client)["key"]
            chain = _version_chain(client, record_id).json()
            csv_lines = _export_csv(client).content.decode("utf-8-sig").splitlines()

        table = next(block for block in page["blocks"] if block["type"] == "table")
        assert (table["export"], "description" in table["columns"]) == (True, False)
        assert "description" in {f["name"] for f in chain["model"]["fields"]}
        assert chain["versions"][0]["data"]["description"] == notes
        assert csv_lines[0] == "Trip purpose;Employee;Trip total;Departure date;Return date;Status;Version;Changes;Description;Last submitted;Receipt"
        assert notes in csv_lines[1]


def test_read_permission(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = _setup(db)
        _create_record(wf)

        client = Client()
        with override_get_user(client=client, user=wf.user("editor").user), disable_role_check(client):
            record_id = _head_item(client)["key"]
        with override_get_user(client=client, user=wf.user("viewer").user), disable_role_check(client):
            viewer_rows = _list_rows(client)
            # The report of someone else, asked for as the department would and by its id.
            as_department = client.root_client.get(_url(client, "pages_list_records"), params={"params": json.dumps({"own_only": False})})
            items_url = client.root_client.app.url_path_for("pages_list_records", page_name="demo_expense_records", source_name="demo_trip_items")
            items = client.root_client.get(items_url, params={"params": json.dumps({"expense_id": record_id})})
            chain = _version_chain(client, record_id)
        with override_get_user(client=client, user=wf.user("outsider").user), disable_role_check(client):
            outsider_rows = _list_rows(client)
            outsider_export = _export_csv(client)

        # An employee reads their own reports only.
        assert viewer_rows.status_code == 200 and viewer_rows.json()["COUNT"] == 0
        assert (as_department.json()["COUNT"], items.json()["COUNT"], chain.status_code) == (0, 0, 404)
        # Without a role of the page, the expenses are not there.
        assert (outsider_rows.status_code, outsider_export.status_code) == (404, 404)


def test_receipt_attachment_downloads(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = _setup(db)
        _create_record(wf)

        client = Client()
        with override_get_user(client=client, user=wf.user("editor").user), disable_role_check(client):
            row = _head_item(client)
            params = {"expense_id": row["key"]}
            source = {"page_name": "demo_expense_records", "source_name": "demo_trip_items"}
            url = client.root_client.app.url_path_for
            query = {"params": json.dumps(params)}
            item = client.root_client.get(url("pages_list_records", **source), params=query).json()["ITEMS"][0]
            args = {**source, "key": item["key"], "version": "1"}
            receipt = item["data"]["receipt"][0]
            resp = client.root_client.get(url("pages_download_record_attachment", **args, file_hash=receipt["hash"]), params=query)
            wrong = client.root_client.get(url("pages_download_record_attachment", **args, file_hash="missing"), params=query)

        assert resp.status_code == 200
        assert resp.content == _PNG_BYTES
        assert "receipt.png" in resp.headers.get("content-disposition", "")
        assert wrong.status_code == 404


def test_change_creates_new_version(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = _setup(db)
        _create_record(wf, amount=42.5)

        client = Client()
        with override_get_user(client=client, user=wf.user("editor").user), disable_role_check(client):
            record_id = _head_item(client)["key"]
            start = _start_edit(client, record_id)
            change_id = start.json()["workflow_instance_id"]  # the new workflow instance

        _drop_read_snapshot(db)  # see the change instance the action endpoint just committed
        # Editor completes the (prefilled) change form with a new amount. The source
        # id is a server-set technical variable carried by the engine — not a form
        # field — so the submission carries only the user-editable fields.
        original = wf.user("editor").get_usertasks(uuid.UUID(change_id), 1)[0].data["line_items"][0]
        wf.user("editor").submit(
            task_data=trip("Lunch", 99.0, "Food", receipt=original["receipt"]),
            workflow_instance_id=uuid.UUID(change_id),
        )

        with override_get_user(client=client, user=wf.user("editor").user), disable_role_check(client):
            rows = _list_rows(client).json()
            chain = _version_chain(client, record_id).json()

        assert start.status_code == 200
        # The records are the current versions — same id, new version.
        assert rows["COUNT"] == 1
        head = rows["ITEMS"][0]
        assert head["key"] == record_id
        assert head["data"]["version"] == 2
        assert head["data"]["amount"] == 99.0
        # The version chain holds both versions of the one record, oldest first.
        assert [v["data"]["version"] for v in chain["versions"]] == [1, 2]
        assert [v["data"]["amount"] for v in chain["versions"]] == [42.5, 99.0]
        # Dates and retained receipts remain available on the corrected report.
        assert [v["data"]["trip_start"] for v in chain["versions"]] == ["2026-05-12", "2026-05-12"]
        with override_get_user(client=client, user=wf.user("editor").user), disable_role_check(client):
            url = client.root_client.app.url_path_for("pages_list_records", page_name="demo_expense_records", source_name="demo_trip_items")
            items = client.root_client.get(url, params={"params": json.dumps({"expense_id": record_id})}).json()["ITEMS"]
        assert [(item["data"]["amount"], item["data"]["receipt"][0]["hash"]) for item in items] == [(99, original["receipt"]["hash"])]
        # Per-version metadata: each version records what its workflow did.
        assert [v["action"] for v in chain["versions"]] == ["CREATE", "UPDATE"]
        # The chain carries the head's available follow-up actions (editor, open row).
        assert {a["key"] for a in chain["actions"]} == {"edit"}


def test_change_prefills_from_source_before_first_user_task(db_engine_ctx):
    """The first correction task includes the submitted positions and their original receipts."""
    with db_engine_ctx():
        db = SessionLocal()
        wf = _setup(db)
        _create_record(wf, title="Lunch", amount=42.5, category="Food")

        client = Client()
        with override_get_user(client=client, user=wf.user("editor").user), disable_role_check(client):
            record_id = _head_item(client)["key"]
            change_id = _start_edit(client, record_id).json()["workflow_instance_id"]

        _drop_read_snapshot(db)  # see the change instance the action endpoint just committed
        ready = wf.user("editor").get_usertasks(uuid.UUID(change_id), 1)
        data = ready[0].data
        # The early service task saw the technical source_id in task_data ...
        assert data["source_id"] == record_id
        # The source provides the line details and linked receipt.
        assert data["line_items"][0]["category"] == "Food"
        assert data["line_items"][0]["receipt"]["filename"] == "receipt.png"
        # The action payload's own prefill still applies to the first form unchanged.
        assert data["title"] == "Lunch"
        assert data["line_items"][0]["line_amount"] == 42.5


def test_change_ignores_injected_source_id(db_engine_ctx):
    """An injected ``source_id`` in the submission has no effect.

    The source id is a server-set technical variable, not a form field, so a client
    that smuggles it into the user-task submission has it stripped as an unknown
    field — the new version is appended to the real (server-seeded) record, never
    to the injected id.
    """
    with db_engine_ctx():
        db = SessionLocal()
        wf = _setup(db)
        _create_record(wf, amount=42.5)

        client = Client()
        with override_get_user(client=client, user=wf.user("editor").user), disable_role_check(client):
            record_id = _head_item(client)["key"]
            change_id = _start_edit(client, record_id).json()["workflow_instance_id"]

        _drop_read_snapshot(db)  # see the change instance the action endpoint just committed
        # Smuggle a foreign source id into the submission.
        injected = str(uuid.uuid4())
        wf.user("editor").submit(
            task_data=trip("X", 1.0, "Office", source_id=injected),
            workflow_instance_id=uuid.UUID(change_id),
        )

        with SessionMaker() as s:
            real_versions = s.scalars(select(DemoExpense).where(DemoExpense.id == uuid.UUID(record_id))).all()
            injected_rows = s.scalars(select(DemoExpense).where(DemoExpense.id == uuid.UUID(injected))).all()
        # The new version was appended to the real record (v1 + v2), not the injected id.
        assert sorted(r.version for r in real_versions) == [1, 2]
        assert injected_rows == []


def test_an_employee_corrects_their_own_report(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        wf = _setup(db, start_user="viewer")
        _create_record(wf, user="viewer")

        client = Client()
        with override_get_user(client=client, user=wf.user("viewer").user), disable_role_check(client):
            row = _head_item(client)
            resp = _start_edit(client, row["key"])

        assert [action["key"] for action in row["actions"]] == ["edit"]
        assert resp.status_code == 200
