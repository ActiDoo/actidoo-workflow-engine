# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""A data source that delivers the records of a data model: their versions and files."""

import datetime
import uuid

import pytest
from sqlalchemy import String, column, func, select
from sqlalchemy.orm import Mapped, mapped_column
from starlette.datastructures import QueryParams

from actidoo_wfe.database import SessionLocal, SessionMaker
from actidoo_wfe.wf import repository, service_data_sources
from actidoo_wfe.wf.bff import tables
from actidoo_wfe.wf.exceptions import DataSourceRecordNotFoundError, DataSourceResourceError
from actidoo_wfe.wf.models import DataModelFile, DataModelMixin, WorkflowManagedMixin, extension_model_base
from actidoo_wfe.wf.registry_data_model import DataModelDescriptor, data_model_registry
from actidoo_wfe.wf.service_data_sources import ActionDef, FieldDef, data_source_registry, register_data_source
from actidoo_wfe.wf.tests.helpers.workflow_dummy import WorkflowDummy

_Base = extension_model_base("srcrec")


class Asset(_Base, WorkflowManagedMixin):
    _ext_table = "asset"
    __abstract__ = False
    name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    owner: Mapped[str | None] = mapped_column(String(100), nullable=True)


class Shelf(_Base, DataModelMixin):
    _ext_table = "shelf"
    __abstract__ = False


@pytest.fixture(autouse=True)
def _own_registrations(isolated_data_model_registry, isolated_data_source_registry, isolated_catalogs):
    data_model_registry.register(DataModelDescriptor(name="Asset", model_class=Asset, namespace="srcrec", is_versioned=True))
    data_model_registry.register(DataModelDescriptor(name="Shelf", model_class=Shelf, namespace="srcrec"))


def _register_assets(**options):
    """The assets of one owner, or all of them, each with its scans."""

    @register_data_source(name="assets", model="Asset", fields=[FieldDef("title"), FieldDef("name"), FieldDef("scan", type="file")], **options)
    def assets(src, user, *, owner: str | None = None):
        asset = src.model("Asset")
        query = select(asset.c.id, asset.c.title, asset.c.name).where(asset.c.is_current)
        return query if owner is None else query.where(asset.c.owner == owner)

    return assets


def _users(db) -> WorkflowDummy:
    for model in (Asset, Shelf):
        model.__table__.create(bind=SessionMaker.kw["bind"], checkfirst=True)
    return WorkflowDummy(db_session=db, users_with_roles={"anna": ["wf-user"]})


def _seed(record_id: uuid.UUID, *, version=1, is_current=True, name="Printer", owner="anna") -> None:
    with SessionMaker() as db, db.begin():
        db.add(Asset(id=record_id, version=version, is_current=is_current, workflow_instance_id=uuid.uuid4(), title=f"{name} v{version}", name=name, owner=owner))


def _seed_file(record_id: uuid.UUID, *, version: int, file_hash: str, field="scan", filename="scan.pdf") -> None:
    with SessionMaker() as db, db.begin():
        attachment = repository.store_attachment(db=db, filename=filename, mimetype="application/pdf", data=file_hash.encode(), hash=file_hash)
        db.add(DataModelFile(model_name="Asset", row_id=record_id, row_version=version, field_name=field, workflow_attachment_id=attachment.id, filename=filename, mimetype="application/pdf", position=0))


def _records(db, users: WorkflowDummy, params=None, query=""):
    user = repository.load_user(db, users.user("anna").user.id)
    records = service_data_sources.query_records(user, "assets", params or {})
    return tables.record_page(db, records, QueryParams(query))


# --- Declaration -----------------------------------------------------------


def test_a_source_names_the_model_whose_records_it_delivers():
    _register_assets()

    source = data_source_registry.get("assets")
    # The id of the record is the key, and the model is among what the source reads.
    assert (source.model, source.key, source.data_models) == ("Asset", "id", ("Asset",))
    assert data_source_registry.validate(workflow_exists=lambda name: True) == []


def test_the_model_of_a_source_keeps_versions():
    @register_data_source(name="shelves", model="Shelf", fields=[])
    def shelves(src, user):
        return select(src.model("Shelf").c.id)

    assert data_source_registry.validate(workflow_exists=lambda name: True) == [
        "Data source 'shelves' delivers the records of 'Shelf', which is no workflow-managed data model (WorkflowManagedMixin).",
    ]


# --- Records ---------------------------------------------------------------


def test_a_record_of_a_model_carries_its_current_version_and_the_files_of_that_version(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_assets()
        printer, scanner = uuid.uuid4(), uuid.uuid4()
        _seed(printer, version=1, is_current=False)
        _seed(printer, version=2)
        _seed(scanner, name="Scanner", owner="ben")
        _seed_file(printer, version=1, file_hash="old")
        _seed_file(printer, version=2, file_hash="new", filename="new.pdf")
        # The source does not declare this field of the model.
        _seed_file(printer, version=2, file_hash="hidden", field="contract")

        records = _records(db, users, params={"owner": "anna"})

        assert records.data_model == "Asset"
        (record,) = records.ITEMS
        assert (record.key, record.data["title"], record.data["version"]) == (str(printer), "Printer v2", 2)
        assert [(file["hash"], file["filename"]) for file in record.data["scan"]] == [("new", "new.pdf")]
        assert "contract" not in record.data

        # A file field has no column: the table shows it, but neither sorts nor filters by it.
        scan = next(field for field in records.model.fields if field.name == "scan")
        assert (scan.type, scan.virtual, scan.sortable, scan.filterable) == ("file", True, False, False)
        assert [field.name for field in records.model.fields] == ["title", "name", "scan"]

        # A record without files has an empty field.
        assert next(item for item in _records(db, users).ITEMS if item.key == str(scanner)).data["scan"] == []


def test_a_source_that_delivers_two_versions_of_a_record_offers_and_starts_no_action(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        printer = uuid.uuid4()
        _seed(printer, version=1, is_current=False, name="Old")
        _seed(printer, version=2, name="New")
        seeded = []
        retire = ActionDef(
            key="retire",
            label="Retire",
            target="TestFlowBff",
            row_filter=lambda query, db, user: query.where(column("name") == "New"),
            payload=lambda record: seeded.append(record.name) or {},
        )

        @register_data_source(name="assets", model="Asset", fields=[FieldDef("name")], actions=[retire])
        def assets(src, user, *, current: bool = False):
            asset = src.model("Asset")
            query = select(asset.c.id, asset.c.name)
            # Without this condition the source is defective: it delivers every version under the key of the record.
            return query.where(asset.c.is_current) if current else query

        def start(**params):
            user = repository.load_user(db, users.user("anna").user.id)
            return service_data_sources.record_action(db=db, user=user, source_name="assets", params=params, key=str(printer), action_key="retire")

        # Whichever of the two versions a page shows, it offers nothing.
        for sort in ("name.asc", "name.desc"):
            (shown,) = _records(db, users, query=f"limit=1&sort={sort}").ITEMS
            assert shown.actions == []
        with pytest.raises(DataSourceResourceError):
            start()
        assert seeded == []

        (shown,) = _records(db, users, params={"current": True}).ITEMS
        assert [action.key for action in shown.actions] == ["retire"]
        assert (start(current=True)[0], seeded) == ("TestFlowBff", ["New"])


# --- Versions and files ----------------------------------------------------


def _versions(db, users: WorkflowDummy, key, params=None):
    user = repository.load_user(db, users.user("anna").user.id)
    return service_data_sources.record_versions(db=db, user=user, source_name="assets", params=params or {}, key=str(key))


def _file(db, users: WorkflowDummy, key, version: int, file_hash: str, params=None):
    user = repository.load_user(db, users.user("anna").user.id)
    return service_data_sources.load_record_file(db=db, user=user, source_name="assets", params=params or {}, key=str(key), version=version, file_hash=file_hash)


def test_the_versions_of_a_record_show_what_the_source_declares_and_delivers(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_assets(actions=[ActionDef(key="retire", label="Retire", target="TestFlowBff")])
        printer = uuid.uuid4()
        _seed(printer, version=1, is_current=False, name="Old printer")
        _seed(printer, version=2)
        _seed_file(printer, version=1, file_hash="old")

        chain = _versions(db, users, printer)

        # Oldest first, each with its own values and files. The owner is a column
        # of the model, but the source does not deliver it.
        assert [(entry.data["version"], entry.data["name"], [file["hash"] for file in entry.data["scan"]]) for entry in chain.versions] == [
            (1, "Old printer", ["old"]),
            (2, "Printer", []),
        ]
        assert "owner" not in chain.versions[0].data
        assert [field.name for field in chain.model.fields] == ["title", "name", "scan"]
        # The current version offers the follow-up workflows of the record.
        assert [action.key for action in chain.actions] == ["retire"]
        # A version says when it was written, as a time in UTC.
        assert {entry.created_at.utcoffset() for entry in chain.versions} == {datetime.timedelta(0)}


@pytest.mark.parametrize("query_shape", ["alias", "cte", "nested_cte", "mapped_columns"])
def test_versions_use_the_values_projected_by_the_source(db_engine_ctx, query_shape):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        record_id = uuid.uuid4()
        _seed(record_id, version=1, is_current=False, name="Previous name")
        _seed(record_id, version=2, name="Current name")

        @register_data_source(name="assets", model="Asset", fields=[FieldDef("name"), FieldDef("caption")])
        def assets(src, user):
            if query_shape == "mapped_columns":
                return select(Asset.id, func.left(Asset.name, 1).label("name"), Asset.title.label("caption")).where(Asset.is_current)
            table = src.model("Asset")
            if query_shape == "nested_cte":
                cte = select(table).cte("assets_cte")
                asset = select(cte).add_cte(cte, nest_here=True).subquery()
            elif query_shape == "cte":
                asset = select(table).cte("assets_cte")
            else:
                asset = table.alias("asset")
            return select(asset.c.id, func.left(asset.c.name, 1).label("name"), asset.c.title.label("caption")).where(asset.c.is_current)

        (current,) = _records(db, users).ITEMS
        versions = _versions(db, users, record_id).versions
        assert [entry.data for entry in versions] == [
            {"version": 1, "name": "P", "caption": "Previous name v1"},
            current.data,
        ]
        assert current.data == {"version": 2, "name": "C", "caption": "Current name v2"}


def test_a_filtered_historical_version_keeps_its_metadata(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_assets()
        record_id = uuid.uuid4()
        _seed(record_id, version=1, is_current=False, owner="ben")
        _seed(record_id, version=2, owner="anna")
        _seed_file(record_id, version=1, file_hash="old")

        old, current = _versions(db, users, record_id, params={"owner": "anna"}).versions
        assert old.created_at is not None
        assert (old.data["version"], old.data["name"], old.data["scan"][0]["hash"]) == (1, None, "old")
        assert (current.data["version"], current.data["name"]) == (2, "Printer")


def test_versions_and_files_are_open_only_for_a_record_the_source_delivers(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        _register_assets()
        printer, scanner = uuid.uuid4(), uuid.uuid4()
        _seed(printer, version=1, is_current=False)
        _seed(printer, version=2)
        _seed(scanner, name="Scanner", owner="ben")
        _seed_file(printer, version=1, file_hash="old")
        _seed_file(printer, version=2, file_hash="hidden", field="contract")
        _seed_file(scanner, version=1, file_hash="foreign")

        # Two fields can link to the same bytes with different filenames.
        _seed_file(printer, version=2, file_hash="shared", field="contract", filename="internal.pdf")
        _seed_file(printer, version=2, file_hash="shared", field="scan", filename="scan.pdf")
        assert _file(db, users, printer, 2, "shared").filename == "scan.pdf"

        # A file of an older version stays reachable through the record as it is now.
        assert (_file(db, users, printer, 1, "old").filename, _file(db, users, printer, 1, "old").data) == ("scan.pdf", b"old")

        for refused in (
            lambda: _versions(db, users, scanner, params={"owner": "anna"}),
            lambda: _versions(db, users, uuid.uuid4()),
            lambda: _versions(db, users, "no-id"),
            lambda: _file(db, users, scanner, 1, "foreign", params={"owner": "anna"}),
            # The file belongs to another version, to a field the source does not declare, or to another record.
            lambda: _file(db, users, printer, 2, "old"),
            lambda: _file(db, users, printer, 2, "hidden"),
            lambda: _file(db, users, printer, 1, "foreign"),
        ):
            with pytest.raises(DataSourceRecordNotFoundError):
                refused()


def test_a_source_without_a_model_has_no_versions(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)
        printer = uuid.uuid4()
        _seed(printer)

        @register_data_source(name="assets", data_models=["Asset"], key="id", fields=[FieldDef("name")])
        def assets(src, user):
            return select(src.model("Asset").c.id, src.model("Asset").c.name)

        with pytest.raises(DataSourceRecordNotFoundError):
            _versions(db, users, printer)


# --- Export ----------------------------------------------------------------


def _export(db, users: WorkflowDummy, params=None, query="") -> list[str]:
    user = repository.load_user(db, users.user("anna").user.id)
    records = service_data_sources.query_records(user, "assets", params or {})
    content, filename = records.csv(db, tables.source_table(db, records, QueryParams(query)).get_all_data())
    assert filename == "assets.csv"
    return content.splitlines()


def test_a_source_exports_its_records_as_csv(db_engine_ctx):
    with db_engine_ctx():
        db = SessionLocal()
        users = _users(db)

        @register_data_source(name="assets", model="Asset", fields=[FieldDef("name", label="Name"), FieldDef("owner", label="Owner"), FieldDef("scan", type="file", label="Scan")])
        def assets(src, user, *, owner: str | None = None):
            asset = src.model("Asset")
            query = select(asset.c.id, asset.c.name, asset.c.owner).where(asset.c.is_current)
            return query if owner is None else query.where(asset.c.owner == owner)

        printer = uuid.uuid4()
        _seed(printer, name="Printer")
        _seed(uuid.uuid4(), name="Scanner", owner="ben")
        _seed(uuid.uuid4(), name="=1+2", owner="carl")
        _seed_file(printer, version=1, file_hash="scan")

        # Every field of the source under its label; a file shows as its name.
        assert _export(db, users, query="sort=name.desc") == ["Name;Owner;Scan", "Scanner;ben;", "Printer;anna;scan.pdf", "'=1+2;carl;"]
        # The export follows the parameters of the source, the search and the filters, but is never cut into pages.
        assert _export(db, users, params={"owner": "ben"}) == ["Name;Owner;Scan", "Scanner;ben;"]
        assert _export(db, users, query="search=Print") == ["Name;Owner;Scan", "Printer;anna;scan.pdf"]
        assert _export(db, users, query="f_owner=carl") == ["Name;Owner;Scan", "'=1+2;carl;"]
        assert len(_export(db, users, query="limit=1&offset=1")) == 4
