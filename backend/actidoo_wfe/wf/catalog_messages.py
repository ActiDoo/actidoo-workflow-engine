# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Extract translatable labels from registered data sources, pages and areas."""

import ast
import inspect
import textwrap
from collections.abc import Callable

from actidoo_wfe.wf.registry_data_source import FieldDef, data_source_registry
from actidoo_wfe.wf.service_pages import area_registry, page_registry


def _field_messages(fields: list[FieldDef]) -> list[str]:
    """The label of every field, each followed by the labels of its values."""
    return [message for field in fields for message in (field.label or "", *(field.values or {}).values())]


def _block_texts(render: Callable) -> list[str]:
    """The labels and titles a page function hands to its blocks.

    Found in the source of the function: texts written out as ``label=``,
    ``title=``, ``empty=``, as an option, or as the text of a heading, a
    paragraph or an expander. A text that is computed cannot be
    found.
    """
    try:
        function = ast.parse(textwrap.dedent(inspect.getsource(render))).body[0]
    except (OSError, TypeError, SyntaxError, IndexError):
        return []
    # The body only: the registration above the function is no block.
    body = function.body if isinstance(function, ast.FunctionDef) else []

    def text(node: ast.AST) -> list[str]:
        return [node.value] if isinstance(node, ast.Constant) and isinstance(node.value, str) else []

    texts: list[str] = []
    for call in (node for statement in body for node in ast.walk(statement) if isinstance(node, ast.Call)):
        if isinstance(call.func, ast.Attribute) and call.func.attr in ("heading", "paragraph", "expander") and call.args:
            texts += text(call.args[0])
        for keyword in call.keywords:
            if keyword.arg in ("label", "title", "empty"):
                texts += text(keyword.value)
            elif keyword.arg == "options" and isinstance(keyword.value, (ast.List, ast.Tuple)):
                for option in keyword.value.elts:
                    # A pair of value and label, or a value that is its own label.
                    texts += text(option.elts[1]) if isinstance(option, ast.Tuple) and len(option.elts) == 2 else text(option)
    return texts


def catalog_messages(catalog_id: str) -> list[str]:
    """The labels of the data sources, pages and areas that name the catalog.

    For a page its title and what its blocks show, for an area its label and the
    labels it gives its entries.
    """
    messages: list[str] = []
    for source in data_source_registry.all():
        if source.catalog == catalog_id:
            messages += [source.label or "", *_field_messages(source.fields), *(action.label for action in source.actions)]
    for page in page_registry.all():
        if page.catalog == catalog_id:
            messages += [page.title or "", *_block_texts(page.render)]
    for declaration in area_registry.declarations():
        if declaration.catalog == catalog_id:
            messages += [declaration.label or "", *(entry.label or "" for entry in declaration.entries)]
    return messages
