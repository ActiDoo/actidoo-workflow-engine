# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""The versions and the files of a record of a data model, as a page gives them."""

import json
import uuid

import pytest
from sqlalchemy import String, select
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.fastapi import app
from actidoo_wfe.testing.pages import render_page
from actidoo_wfe.wf import repository, service_application
from actidoo_wfe.wf.exceptions import DataSourceParameterError, PageDefinitionError
from actidoo_wfe.wf.models import DataModelFile, WorkflowManagedMixin, extension_model_base
from actidoo_wfe.wf.registry_data_model import DataModelDescriptor, data_model_registry
from actidoo_wfe.wf.service_data_sources import FieldDef, register_data_source
from actidoo_wfe.wf.service_pages import Page, record_overview, register_page
from actidoo_wfe.wf.tests.helpers.client import Client
from actidoo_wfe.wf.tests.helpers.overrides import disable_role_check, override_get_user
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

_Base = extension_model_base("pagerec")
NOT_FOUND = (404, {"detail": "Not found"})


class Device(_Base, WorkflowManagedMixin):
    _ext_table = "device"
    __abstract__ = False
    site: Mapped[str | None] = mapped_column(String(100), nullable=True)


@pytest.fixture(autouse=True)
def _registrations(isolated_data_model_registry, isolated_page_registry, isolated_data_source_registry, isolated_catalogs):
    data_model_registry.register(DataModelDescriptor(name="Device", model_class=Device, namespace="pagerec", is_versioned=True))

    @register_data_source(name="devices", model="Device", fields=[FieldDef("title"), FieldDef("manual", type="file")])
    def devices(src, user, *, site: str | None = None):
        device = src.model("Device")
        query = select(device.c.id, device.c.title).where(device.c.is_current)
        return query if site is None else query.where(device.c.site == site)

    @register_page(name="inventory", roles=["facility"], sources=["devices"])
    def inventory(page: Page) -> None:
        page.table("devices", source="devices")


def _users(db) -> WorkflowDummy:
    Device.__table__.create(bind=SessionMaker.kw["bind"], checkfirst=True)
    return WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user", "facility"], "carl": ["wf-user"]})


def _device(*, site="north") -> uuid.UUID:
    """A device with two versions; each holds a manual."""
    device_id = uuid.uuid4()
    with SessionMaker() as db, db.begin():
        for version in (1, 2):
            db.add(Device(id=device_id, version=version, is_current=version == 2, workflow_instance_id=uuid.uuid4(), title=f"Lift v{version}", site=site))
            attachment = repository.store_attachment(db=db, filename=f"manual-{version}.pdf", mimetype="application/pdf", data=f"manual {version}".encode(), hash=f"{device_id}-{version}")
            db.add(DataModelFile(model_name="Device", row_id=device_id, row_version=version, field_name="manual", workflow_attachment_id=attachment.id, filename=f"manual-{version}.pdf", mimetype="application/pdf", position=0))
    return device_id


def _get(users: WorkflowDummy, user: str, route: str, params=None, client_version=1, **path):
    client = Client() if client_version else Client(client_version=None)
    with override_get_user(client=client, user=users.user(user).user), disable_role_check(client):
        return client.root_client.get(app.url_path_for(route, page_name="inventory", source_name="devices", **path), params={"params": json.dumps(params or {})})


def test_a_page_gives_the_versions_and_the_files_of_a_record(db_engine_ctx):
    with db_engine_ctx():
        users = _users(SessionLocal())
        device = _device()

        versions = _get(users, "anna", "pages_record_versions", key=str(device), params={"site": "north"})
        assert versions.status_code == 200
        assert [(entry["data"]["version"], entry["data"]["title"], entry["data"]["manual"][0]["filename"]) for entry in versions.json()["versions"]] == [
            (1, "Lift v1", "manual-1.pdf"),
            (2, "Lift v2", "manual-2.pdf"),
        ]
        # In both answers "model" describes the source; "data_model" names the model whose records it delivers.
        records = _get(users, "anna", "pages_list_records").json()
        assert (records["model"]["name"], records["data_model"], versions.json()["model"]["name"]) == ("devices", "Device", "devices")

        # The browser opens a file by navigation, without the version header.
        file = _get(users, "anna", "pages_download_record_attachment", client_version=None, key=str(device), version=1, file_hash=f"{device}-1")
        assert (file.status_code, file.content) == (200, b"manual 1")
        assert "manual-1.pdf" in file.headers["content-disposition"]


def test_versions_and_files_need_the_page_and_a_record_the_source_delivers(db_engine_ctx):
    with db_engine_ctx():
        users = _users(SessionLocal())
        device = _device()

        def answer(user, route, params=None, **path):
            response = _get(users, user, route, params=params, **path)
            return response.status_code, response.json()

        # Without a role of the page.
        assert answer("carl", "pages_record_versions", key=str(device)) == NOT_FOUND
        assert answer("carl", "pages_download_record_attachment", key=str(device), version=1, file_hash=f"{device}-1") == NOT_FOUND
        # With parameters that leave the record out.
        assert answer("anna", "pages_record_versions", key=str(device), params={"site": "south"}) == NOT_FOUND
        assert answer("anna", "pages_download_record_attachment", key=str(device), version=1, file_hash=f"{device}-1", params={"site": "south"}) == NOT_FOUND
        # A file the record does not hold.
        assert answer("anna", "pages_download_record_attachment", key=str(device), version=1, file_hash="other") == NOT_FOUND


def test_a_page_exports_the_records_of_its_source_as_csv(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _device(site="north")
        _device(site="south")

        @register_page(name="exports", roles=["facility"], sources=["devices"])
        def exports(page: Page) -> None:
            page.table("devices", source="devices", export=True)

        # The table says whether it offers the export.
        assert [block.export for block in render_page(db, "exports", users.user("anna").user.id).blocks] == [True]
        assert [block.export for block in render_page(db, "inventory", users.user("anna").user.id).blocks] == [False]

        # The browser opens the export by navigation, without the version header.
        export = _get(users, "anna", "pages_export_records", client_version=None, params={"site": "north"})
        assert (export.status_code, "devices.csv" in export.headers["content-disposition"]) == (200, True)
        # With the byte order mark, Excel reads the file as UTF-8.
        assert export.content.decode("utf-8-sig").splitlines() == ["title;manual", "Lift v2;manual-2.pdf"]
        assert export.content[:3] == b"\xef\xbb\xbf"

        refused = _get(users, "carl", "pages_export_records")
        assert (refused.status_code, refused.json()) == NOT_FOUND


def test_a_record_overview_is_a_table_with_export_over_the_records_of_a_model(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _device()

        @register_data_source(name="sites", data_models=["Device"], key="site", fields=[FieldDef("site")])
        def sites(src, user):
            return select(src.model("Device").c.site).distinct()

        @register_page(name="overview", roles=["facility"], sources=["devices", "sites"])
        def overview(page: Page) -> None:
            record_overview(page, source="devices", columns=["title"])
            if page.select("more", label="More", options=["", "sites"]):
                record_overview(page, source="sites", key="sites")

        anna = users.user("anna").user.id
        (table,) = [block.model_dump() for block in render_page(db, "overview", anna).blocks if block.type == "table"]
        assert table == {**table, "key": "records", "source": "devices", "title": None, "columns": ["title"], "export": True}
        # It needs a source that names its data model.
        with pytest.raises(PageDefinitionError, match="'sites' names none"):
            render_page(db, "overview", anna, more="sites")


def test_a_page_selects_and_measures_the_records_of_a_model_like_other_records(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        north, south = _device(site="north"), _device(site="south")
        selected = {}

        @register_page(name="selecting", roles=["facility"], sources=["devices"])
        def selecting(page: Page) -> None:
            chosen = page.table("devices", source="devices", params={"site": "north"}, selectable=True)
            selected["key"] = chosen and chosen.key

        anna = users.user("anna").user.id
        # The address names the record by its id; what is no id, or no record of the source, selects nothing.
        for asked, key in ((str(north), str(north)), (str(south), None), ("no-id", None)):
            render_page(db, "selecting", anna, devices=asked)
            assert selected["key"] == key

        count = service_application.get_page_aggregate(db=db, user_id=anna, page_name="inventory", source_name="devices", params={}, measure="count")
        assert [(group.group, group.value) for group in count.groups] == [(None, 2)]
        # A file field is no column of the records: nothing groups by it.
        with pytest.raises(DataSourceParameterError):
            service_application.get_page_aggregate(db=db, user_id=anna, page_name="inventory", source_name="devices", params={}, measure="count", group_by="manual")
        # A table shows it, and a page that sorts by it is told so.
        register_page(name="by_manual", roles=["facility"], sources=["devices"])(lambda page: page.table("devices", source="devices", columns=["title", "manual"], sort="manual.asc"))
        with pytest.raises(PageDefinitionError, match="cannot sort, group or measure by the file field 'manual'"):
            render_page(db, "by_manual", anna)
