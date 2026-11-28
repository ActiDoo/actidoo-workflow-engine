# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

from actidoo_wfe.wf.service_form import make_uischema_read_only

JSONSCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "country": {"type": ["string", "null"]},
        "languages": {"type": "array", "items": {"type": "string"}},
    },
}
UISCHEMA = {
    "name": {"ui:path": ["name"]},
    "country": {"ui:path": ["country"], "ui:widget": "SelectDynamic"},
    "languages": {"ui:path": ["languages"], "ui:widget": "MultiSelectDynamic"},
}
OPTIONS = {
    "country": [("de", "Germany"), ("fr", "France")],
    "languages": [("de", "German"), ("fr", "French"), ("en", "English")],
}


def _read_only(form_data, options=OPTIONS):
    return make_uischema_read_only(UISCHEMA, jsonschema=JSONSCHEMA, resolve_options=lambda path: options.get(path[-1], []), form_data=form_data)


def test_every_field_is_disabled_and_the_given_schemas_stay_untouched():
    uischema, jsonschema = _read_only({"name": "Anna", "country": "de", "languages": ["fr"]})

    assert {key: node["ui:disabled"] for key, node in uischema.items()} == {"name": True, "country": True, "languages": True}
    assert "ui:disabled" not in UISCHEMA["name"]
    assert "oneOf" not in JSONSCHEMA["properties"]["country"]
    assert jsonschema["properties"]["name"] == {"type": "string"}


def test_a_select_that_loads_its_options_knows_the_label_of_the_selected_value():
    uischema, jsonschema = _read_only({"country": "fr", "languages": []})

    assert uischema["country"]["ui:widget"] == "SelectStatic"
    assert jsonschema["properties"]["country"]["oneOf"] == [{"const": "fr", "title": "France"}]


def test_a_multi_select_that_loads_its_options_knows_the_labels_of_the_selected_values():
    uischema, jsonschema = _read_only({"languages": ["en", "de"]})

    assert uischema["languages"]["ui:widget"] == "MultiSelectStatic"
    assert jsonschema["properties"]["languages"]["items"]["oneOf"] == [{"const": "en", "title": "English"}, {"const": "de", "title": "German"}]


def test_a_value_that_is_no_option_any_more_is_shown_as_stored():
    _, jsonschema = _read_only({"country": "xx", "languages": ["en", "yy"]})

    assert jsonschema["properties"]["country"]["oneOf"] == [{"const": "xx", "title": "xx"}]
    assert jsonschema["properties"]["languages"]["items"]["oneOf"] == [{"const": "en", "title": "English"}, {"const": "yy", "title": "yy"}]


def test_without_options_the_select_shows_the_stored_values():
    uischema, jsonschema = _read_only({"country": "fr", "languages": ["en"]}, options={})

    assert (uischema["country"]["ui:widget"], uischema["languages"]["ui:widget"]) == ("SelectStatic", "MultiSelectStatic")
    assert jsonschema["properties"]["country"]["oneOf"] == [{"const": "fr", "title": "fr"}]
    assert jsonschema["properties"]["languages"]["items"]["oneOf"] == [{"const": "en", "title": "en"}]


def test_a_repeating_field_keeps_each_stored_choice_when_labels_are_unavailable():
    rows = {"type": "array", "items": {"type": "object", "properties": {"choice": {"type": "string"}}}}
    ui = {"rows": {"items": {"choice": {"ui:widget": "SelectDynamic", "ui:path": ["rows", "choice"]}}}}
    data = {"rows": [{"choice": "a"}, {}, {"choice": "b"}, {"choice": "a"}]}
    _, schema = make_uischema_read_only(ui, jsonschema={"properties": {"rows": rows}}, resolve_options=lambda path: [], form_data=data)
    assert schema["properties"]["rows"]["items"]["properties"]["choice"]["oneOf"] == [{"const": "a", "title": "a"}, {"const": "b", "title": "b"}]
