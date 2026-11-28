# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Tests for Data Model Persistence."""

from unittest.mock import MagicMock

import pytest
from sqlalchemy import String
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Mapped, mapped_column

from actidoo_wfe.database import Base
from actidoo_wfe.wf.exceptions import DataModelAccessDeniedError, DataModelNotFoundError
from actidoo_wfe.wf.models import DataModelMixin, VersionedMixin, WorkflowManagedMixin, extension_model_base

# Exercise the registration path used by existing extensions against the storage service.
from actidoo_wfe.wf.registry_data_model import register_data_model
from actidoo_wfe.wf.service_data_models import (
    DataModelDescriptor,
    data_model_registry,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_registry(isolated_data_model_registry):
    """Empty registry for this module, restored afterwards - the models
    registered at import time must survive for the rest of the session."""


# ---------------------------------------------------------------------------
# extension_model_base tests
# ---------------------------------------------------------------------------


class TestExtensionModelBase:
    def test_tablename_generation(self):
        TestModel = extension_model_base("testns")

        class Fwa(TestModel):
            _ext_table = "fwa"
            __abstract__ = False
            id: Mapped[str] = mapped_column(String(50), primary_key=True)

        assert Fwa.__tablename__ == "ext_testns_fwa"

    def test_missing_ext_table_raises(self):
        TestModel = extension_model_base("asdf")

        with pytest.raises(ValueError, match="must define '_ext_table'"):

            class Bad(TestModel):
                __abstract__ = False
                id: Mapped[str] = mapped_column(String(50), primary_key=True)

            # Access __tablename__ to trigger the error
            _ = Bad.__tablename__

    def test_namespace_attribute(self):
        TestModel = extension_model_base("myns")
        assert TestModel._ext_namespace == "myns"


# ---------------------------------------------------------------------------
# Identity mixin tests (DataModelMixin / VersionedMixin)
# ---------------------------------------------------------------------------


class TestIdentityMixins:
    def test_versioned_mixin_columns_are_pure_versioning(self):
        TestModel = extension_model_base("mixin_test")

        class MixinModel(TestModel, VersionedMixin):
            _ext_table = "mt"
            __abstract__ = False

        col_names = {col.key for col in sa_inspect(MixinModel).columns}
        assert {"id", "version", "is_current", "created_at"} <= col_names
        # Provenance, action and title belong to WorkflowManagedMixin, not plain versioning.
        assert {"workflow_instance_id", "action", "title"}.isdisjoint(col_names)

    def test_workflow_managed_mixin_columns_present(self):
        TestModel = extension_model_base("wmm_cols")

        class WmmModel(TestModel, WorkflowManagedMixin):
            _ext_table = "wmc"
            __abstract__ = False

        cols = {col.key: col for col in sa_inspect(WmmModel).columns}
        assert {"id", "version", "is_current", "created_at", "workflow_instance_id", "action", "title"} <= set(cols)
        # Provenance is mandatory; title is reserved but nullable.
        assert cols["workflow_instance_id"].nullable is False
        assert cols["title"].nullable is True and cols["title"].info.get("wfe_reserved_title")

    def test_the_creation_time_is_utc_in_a_datetime_column(self):
        """The engine writes it in UTC. It is read with that zone, and the table keeps its DATETIME column."""
        import datetime

        from sqlalchemy.dialects import mysql
        from sqlalchemy.schema import CreateTable

        TestModel = extension_model_base("mixin_created_at")

        class Dated(TestModel, VersionedMixin):
            _ext_table = "dated"
            __abstract__ = False

        column = Dated.__table__.c.created_at
        assert "created_at DATETIME" in str(CreateTable(Dated.__table__).compile(dialect=mysql.dialect()))
        stored = datetime.datetime(2026, 11, 1, 23, 30)
        assert column.type.process_result_value(stored, mysql.dialect()) == datetime.datetime(2026, 11, 1, 23, 30, tzinfo=datetime.timezone.utc)

    def test_versioned_pk_is_id_and_version(self):
        TestModel = extension_model_base("mixin_pk")

        class PkModel(TestModel, VersionedMixin):
            _ext_table = "mpk"
            __abstract__ = False

        pk_names = [col.key for col in sa_inspect(PkModel).primary_key]
        assert pk_names == ["id", "version"]

    def test_data_model_mixin_pk_is_id_only(self):
        TestModel = extension_model_base("mixin_plain")

        class IdOnlyModel(TestModel, DataModelMixin):
            _ext_table = "mplain"
            __abstract__ = False

        pk_names = [col.key for col in sa_inspect(IdOnlyModel).primary_key]
        assert pk_names == ["id"]
        # The base mixin carries no title — a human-readable name is part of the
        # workflow-managed contract, not every model.
        assert "title" not in {col.key for col in sa_inspect(IdOnlyModel).columns}
        # A bare DataModelMixin is not versioned.
        assert not issubclass(IdOnlyModel, VersionedMixin)

    def test_mixin_with_business_columns(self):
        TestModel = extension_model_base("mixin_biz")

        class BizModel(TestModel, VersionedMixin):
            _ext_table = "mbiz"
            __abstract__ = False
            status: Mapped[str | None] = mapped_column(String(50), nullable=True)

        col_names = {col.key for col in sa_inspect(BizModel).columns}
        assert "status" in col_names
        assert "id" in col_names


# ---------------------------------------------------------------------------
# DataModelRegistry tests
# ---------------------------------------------------------------------------


class TestDataModelRegistry:
    def test_register_model(self):
        TestModel = extension_model_base("test")

        class Item(TestModel):
            _ext_table = "item"
            __abstract__ = False
            id: Mapped[str] = mapped_column(String(50), primary_key=True)

        descriptor = DataModelDescriptor(name="Item", model_class=Item, namespace="test")
        data_model_registry.register(descriptor)
        assert "Item" in data_model_registry.list_names()

    def test_register_duplicate_same_class(self):
        TestModel = extension_model_base("test2")

        class Item2(TestModel):
            _ext_table = "item2"
            __abstract__ = False
            id: Mapped[str] = mapped_column(String(50), primary_key=True)

        d = DataModelDescriptor(name="Item2", model_class=Item2, namespace="test2")
        data_model_registry.register(d)
        data_model_registry.register(d)  # dedup, no error
        assert data_model_registry.list_names().count("Item2") == 1

    def test_register_duplicate_different_class(self):
        TestModel = extension_model_base("test3")

        class ItemA(TestModel):
            _ext_table = "itema"
            __abstract__ = False
            id: Mapped[str] = mapped_column(String(50), primary_key=True)

        class ItemB(TestModel):
            _ext_table = "itemb"
            __abstract__ = False
            id: Mapped[str] = mapped_column(String(50), primary_key=True)

        d1 = DataModelDescriptor(name="ConflictItem", model_class=ItemA, namespace="test3")
        d2 = DataModelDescriptor(name="ConflictItem", model_class=ItemB, namespace="test3")
        data_model_registry.register(d1)
        with pytest.raises(ValueError, match="already registered"):
            data_model_registry.register(d2)

    def test_get_not_found(self):
        with pytest.raises(DataModelNotFoundError):
            data_model_registry.get("nonexistent")

    def test_clear_registry(self):
        d = DataModelDescriptor(name="X", model_class=Base, namespace="x")
        data_model_registry.register(d)
        data_model_registry.clear()
        assert data_model_registry.list_names() == []


# ---------------------------------------------------------------------------
# @register_data_model decorator tests
# ---------------------------------------------------------------------------


class TestRegisterDataModelDecorator:
    def test_decorator_registers_immediately(self):
        TestModel = extension_model_base("dec_test")

        @register_data_model(name="DecTestModel")
        class DecTestModel(TestModel):
            _ext_table = "dte"
            __abstract__ = False
            id: Mapped[str] = mapped_column(String(50), primary_key=True)

        assert "DecTestModel" in data_model_registry.list_names()

    def test_a_workflow_managed_model_is_marked_versioned(self):
        TestModel = extension_model_base("dec_mixin_test")

        @register_data_model(name="ManagedModel")
        class ManagedModel(TestModel, WorkflowManagedMixin):
            _ext_table = "gam"
            __abstract__ = False

        assert data_model_registry.get("ManagedModel").is_versioned is True

    def test_own_title_column_is_rejected(self):
        """A model shadowing the reserved record title must fail at registration."""
        TestModel = extension_model_base("dec_title_clash")

        with pytest.raises(TypeError, match="reserved"):

            @register_data_model(name="TitleClash")
            class TitleClash(TestModel, WorkflowManagedMixin):
                _ext_table = "tcl"
                __abstract__ = False
                title: Mapped[str | None] = mapped_column(String(500), nullable=True)

# ---------------------------------------------------------------------------
# Dependency Enforcement tests
# ---------------------------------------------------------------------------


class TestDependencyEnforcement:
    def test_get_model_allowed(self):
        TestModel = extension_model_base("enf_test")

        @register_data_model(name="AllowedModel")
        class AllowedModel(TestModel):
            _ext_table = "ae2"
            __abstract__ = False
            id: Mapped[str] = mapped_column(String(50), primary_key=True)

        from actidoo_wfe.wf.service_task_helper import ServiceTaskHelper

        sth = object.__new__(ServiceTaskHelper)
        sth._allowed_data_models = {"AllowedModel"}
        sth.db = MagicMock()

        model_class = sth.get_model("AllowedModel")
        assert model_class is AllowedModel

    def test_get_model_denied(self):
        from actidoo_wfe.wf.service_task_helper import ServiceTaskHelper

        sth = object.__new__(ServiceTaskHelper)
        sth._allowed_data_models = set()
        sth.db = MagicMock()

        with pytest.raises(DataModelAccessDeniedError, match="Access denied"):
            sth.get_model("ForbiddenModel")

    def test_enforcement_oth(self):
        from actidoo_wfe.wf.option_task_helper import OptionTaskHelper

        oth = object.__new__(OptionTaskHelper)
        oth._allowed_data_models = set()
        oth.db = MagicMock()

        with pytest.raises(DataModelAccessDeniedError):
            oth.get_model("SomeModel")

    def test_enforcement_vth(self):
        from actidoo_wfe.wf.validation_task_helper import ValidationTaskHelper

        vth = object.__new__(ValidationTaskHelper)
        vth._allowed_data_models = set()
        vth.db = MagicMock()

        with pytest.raises(DataModelAccessDeniedError):
            vth.get_model("SomeModel")


# ---------------------------------------------------------------------------
# Reverse-scan cache (workflows_using_model)
# ---------------------------------------------------------------------------


class TestReverseScanCache:
    def test_rebuilds_only_when_workflow_set_changes(self, monkeypatch):
        """The cache is keyed on the workflow *set*: a new workflow set rebuilds it,
        the same set reuses it."""
        import types

        from actidoo_wfe.wf import providers

        # start from a clean cache
        providers._model_to_workflows.cache_clear()

        names = ["wf-a"]

        def fake_import(module_path):
            module = types.ModuleType(module_path)
            module.DATA_MODELS = ["M"]
            return module

        monkeypatch.setattr(providers, "iter_workflow_names", lambda: list(names))
        monkeypatch.setattr(providers, "get_workflow_module_path", lambda name: f"fake.{name}")
        monkeypatch.setattr(providers.importlib, "import_module", fake_import)

        assert providers.workflows_using_model("M") == ["wf-a"]
        # same set -> served from cache, no rebuild
        assert providers.workflows_using_model("M") == ["wf-a"]
        assert providers._model_to_workflows.cache_info().misses == 1

        # the workflow set changes -> different cache key -> rebuild
        names.append("wf-b")
        assert sorted(providers.workflows_using_model("M")) == ["wf-a", "wf-b"]
        assert providers._model_to_workflows.cache_info().misses == 2

        # reset so later tests recompute against the real provider
        providers._model_to_workflows.cache_clear()
