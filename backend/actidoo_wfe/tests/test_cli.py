# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import pytest
import typer
from babel.messages.pofile import read_po
from typer.testing import CliRunner

from actidoo_wfe import i18n
from actidoo_wfe.cli import app
from actidoo_wfe.wf.cli_i18n import extract_catalog, update_catalog
from actidoo_wfe.wf.service_data_sources import FieldDef, register_data_source
from actidoo_wfe.wf.service_pages import register_page


def test_i18n_group_holds_the_workflow_and_the_catalog_commands():
    result = CliRunner().invoke(app, ["i18n", "--help"])

    assert result.exit_code == 0
    for command in ("extract", "extract-all", "update", "update-all", "extract-catalog", "update-catalog"):
        assert f" {command} " in result.output


def test_a_registered_catalog_is_extracted_and_updated(tmp_path, isolated_catalogs, isolated_data_source_registry, isolated_page_registry):
    i18n.register_catalog("sales", tmp_path)
    register_data_source(name="orders", label="Orders", catalog="sales", workflows=["TestFlowBff"], key="id", fields=[FieldDef("title", label="Title")])(lambda src, user: None)

    @register_page(name="orders", title="Order overview", catalog="sales", roles=["sales"], sources=["orders"])
    def orders(page):
        page.table("orders", source="orders")
        page.timeline([], title="History")

    # Called directly: run through the group, the commands would scan for registrations a second time.
    extract_catalog("sales")
    update_catalog("sales", "de")

    with open(tmp_path / "locales" / "de" / "LC_MESSAGES" / "sales.po", "rb") as f:
        assert [message.id for message in read_po(f) if message.id] == ["Orders", "Title", "Order overview", "History"]


def test_an_unregistered_catalog_is_refused(isolated_catalogs):
    with pytest.raises(typer.BadParameter, match="'missing' is not registered"):
        extract_catalog("missing")
    with pytest.raises(typer.BadParameter, match="'missing' is not registered"):
        update_catalog("missing", "de")
