# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

import pytest
from babel.messages.catalog import Catalog
from babel.messages.pofile import read_po, write_po

from actidoo_wfe import i18n


@pytest.fixture(autouse=True)
def _own_catalogs(isolated_catalogs):
    pass


def _catalog_directory(tmp_path, catalog_id, translations):
    po = tmp_path / "locales" / "de" / "LC_MESSAGES" / f"{catalog_id}.po"
    po.parent.mkdir(parents=True)
    catalog = Catalog(locale="de")
    for msgid, msgstr in translations.items():
        catalog.add(id=msgid, string=msgstr)
    with open(po, "wb") as f:
        write_po(f, catalog)
    return tmp_path


def test_a_label_is_translated_from_its_registered_catalog(tmp_path):
    i18n.register_catalog("demo", _catalog_directory(tmp_path, "demo", {"Status": "Zustand"}))

    assert i18n.translate_label("Status", "demo", "de-DE") == "Zustand"
    assert i18n.translate_label("Status", "demo", "en-US") == "Status"
    assert i18n.translate_label("Unknown", "demo", "de-DE") == "Unknown"


def test_a_label_without_a_catalog_stays_as_written():
    assert i18n.translate_label("Status", None, "de-DE") == "Status"


def test_registering_a_catalog_needs_its_directory(tmp_path):
    with pytest.raises(FileNotFoundError, match="demo"):
        i18n.register_catalog("demo", tmp_path / "missing")

    assert not i18n.is_catalog_registered("demo")


def test_a_catalog_id_belongs_to_one_directory(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    i18n.register_catalog("demo", first)
    # Registering the same directory again is what a re-imported module does.
    i18n.register_catalog("demo", first)

    with pytest.raises(ValueError, match="already registered"):
        i18n.register_catalog("demo", second)


def test_the_template_of_a_catalog_holds_each_message_once(tmp_path):
    i18n.register_catalog("demo", tmp_path)

    pot = i18n.write_catalog_template("demo", ["Status", "Title", "Status", "", "  "])

    assert pot == tmp_path / "demo.pot"
    with open(pot, "rb") as f:
        assert [message.id for message in read_po(f) if message.id] == ["Status", "Title"]


def test_updating_a_catalog_keeps_translations_by_message(tmp_path):
    i18n.register_catalog("demo", _catalog_directory(tmp_path, "demo", {"Status": "Zustand", "Gone": "Weg"}))
    i18n.write_catalog_template("demo", ["Status", "Title"])

    po = i18n.update_registered_catalog("demo", "de")

    assert po == tmp_path / "locales" / "de" / "LC_MESSAGES" / "demo.po"
    with open(po, "rb") as f:
        assert {message.id: message.string for message in read_po(f) if message.id} == {"Status": "Zustand", "Title": ""}
    # A locale without a file gets one with every message untranslated.
    with open(i18n.update_registered_catalog("demo", "fr"), "rb") as f:
        assert {message.id: message.string for message in read_po(f) if message.id} == {"Status": "", "Title": ""}


def test_an_unregistered_catalog_is_named():
    with pytest.raises(KeyError, match="'missing' is not registered"):
        i18n.write_catalog_template("missing", ["Status"])
    with pytest.raises(KeyError, match="'missing' is not registered"):
        i18n.update_registered_catalog("missing", "de")
