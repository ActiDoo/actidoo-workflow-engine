# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import types

import venusian

from actidoo_wfe.venusian_scan import ENTRY_POINT_GROUP, discover_venusian_scan_targets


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


def test_scanning_an_imported_extension_repopulates_its_registries(
    isolated_data_model_registry, isolated_data_source_registry, isolated_projection_registry, isolated_page_registry, isolated_area_registry, isolated_catalogs,
):
    from actidoo_wfe import i18n
    from actidoo_wfe.wf.testdata import demo_expenses
    from actidoo_wfe.wf.testdata.datamodels import demo_expense_model

    def declarations():
        return (
            isolated_data_model_registry.list_names(),
            [source.name for source in isolated_data_source_registry.all()],
            [projection.name for projection in isolated_projection_registry.all()],
            [page.name for page in isolated_page_registry.all()],
            isolated_area_registry.declarations(),
            i18n.is_catalog_registered("demo_data"),
        )

    def scan():
        scanner = venusian.Scanner()
        scanner.scan(demo_expense_model)
        scanner.scan(demo_expenses)

    scan()
    first = declarations()
    assert all(first)
    for registry in (isolated_data_model_registry, isolated_data_source_registry, isolated_projection_registry, isolated_page_registry, isolated_area_registry):
        registry.clear()
    isolated_catalogs.clear()
    scan()
    scan()
    assert declarations() == first
