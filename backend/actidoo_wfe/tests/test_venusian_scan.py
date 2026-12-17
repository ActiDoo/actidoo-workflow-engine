# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import importlib.util
import types

from actidoo_wfe.venusian_scan import ENTRY_POINT_GROUP, discover_venusian_scan_targets, scan_modules


def test_discover_targets_loads_modules(monkeypatch):
    loaded = {"count": 0}

    class FakeEntryPoint:
        name = "ext"

        def load(self):
            loaded["count"] += 1
            return "math"

    def fake_entry_points():
        class EPCollection:
            def select(self, group):
                return [FakeEntryPoint()] if group == ENTRY_POINT_GROUP else []

        return EPCollection()

    monkeypatch.setattr("actidoo_wfe.venusian_scan.metadata.entry_points", fake_entry_points)

    targets = discover_venusian_scan_targets(default_modules=[])

    assert loaded["count"] == 1
    assert any(mod.__name__ == "math" for mod in targets)


def test_discover_targets_ignores_duplicates(monkeypatch):
    mod = types.ModuleType("dummy")

    class FakeEntryPoint:
        name = "ext"

        def load(self):
            return mod

    def fake_entry_points():
        class EPCollection:
            def select(self, group):
                return [FakeEntryPoint()] if group == ENTRY_POINT_GROUP else []

        return EPCollection()

    monkeypatch.setattr("actidoo_wfe.venusian_scan.metadata.entry_points", fake_entry_points)

    targets = discover_venusian_scan_targets(default_modules=[mod])

    assert targets.count(mod) == 1


def test_disabled_demo_modules_register_nothing_on_import_or_scan(
    monkeypatch, isolated_data_model_registry, isolated_data_source_registry, isolated_projection_registry, isolated_page_registry, isolated_area_registry, isolated_catalogs,
):
    from actidoo_wfe.settings import settings
    from actidoo_wfe.wf import events
    from actidoo_wfe.wf.testdata import demo_expenses, demo_leave
    from actidoo_wfe.wf.testdata.datamodels import demo_expense_model, demo_leave_model

    monkeypatch.setattr(settings, "show_test_workflows", False)
    monkeypatch.setattr(events, "transactional_handlers", {})
    # Use fresh namespaces to avoid replaying the enabled test session's decorators.
    for module in (demo_expense_model, demo_leave_model, demo_expenses, demo_leave):
        spec = module.__spec__
        assert spec and spec.loader
        fresh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fresh)
        scan_modules(fresh)

    assert isolated_data_model_registry.list_names() == []
    assert not isolated_data_source_registry.all()
    assert not isolated_projection_registry.all()
    assert not isolated_page_registry.all()
    assert not isolated_area_registry.declarations()
    assert not isolated_catalogs
    assert not events.transactional_handlers


def test_scanning_an_imported_extension_repopulates_its_registries(
    isolated_data_model_registry, isolated_data_source_registry, isolated_projection_registry, isolated_page_registry, isolated_area_registry, isolated_catalogs,
):
    from actidoo_wfe import i18n
    from actidoo_wfe.wf import events
    from actidoo_wfe.wf.testdata import demo_expenses, demo_leave
    from actidoo_wfe.wf.testdata.datamodels import demo_expense_model, demo_leave_model

    def declarations():
        return (
            isolated_data_model_registry.list_names(),
            [source.name for source in isolated_data_source_registry.all()],
            [projection.name for projection in isolated_projection_registry.all()],
            [page.name for page in isolated_page_registry.all()],
            isolated_area_registry.declarations(),
            i18n.is_catalog_registered("demo_data"),
            i18n.is_catalog_registered("demo_pages"),
        )

    def scan():
        scan_modules(demo_expense_model, demo_expenses, demo_leave_model, demo_leave)

    scan()
    first = declarations()
    assert all(first)
    assert set(first[0]) == {"DemoLeaveRequest", "DemoTravelExpenseClaim", "DemoTravelExpenseClaimItem"}
    for registry in (isolated_data_model_registry, isolated_data_source_registry, isolated_projection_registry, isolated_page_registry, isolated_area_registry):
        registry.clear()
    isolated_catalogs.clear()
    scan()
    scan()
    assert declarations() == first
    assert events.transactional_handlers[events.WorkflowInstanceStoredEvent].count(demo_leave._record_outcome) == 1
