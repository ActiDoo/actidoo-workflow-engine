# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import ast
import inspect
import textwrap
from collections.abc import Callable, Sequence

import typer

from actidoo_wfe import i18n
from actidoo_wfe.wf import providers as workflow_providers
from actidoo_wfe.wf import service_i18n
from actidoo_wfe.wf.service_data_sources import FieldDef, data_source_registry
from actidoo_wfe.wf.service_pages import area_registry, page_registry

# The developer CLI mounts these commands as ``python -m actidoo_wfe.cli i18n``.
app = typer.Typer(help="Extract and update translation catalogs (the engine reads .po files directly)")


@app.callback()
def _scan_extensions() -> None:
    """Fill the workflow-provider and data-model registries before any command runs.

    Mirrors the app-startup venusian scan (extensions register their workflow
    providers and data models through decorators); needed because the CLI runs
    without the FastAPI lifespan.
    """
    from actidoo_wfe.venusian_scan import run_venusian_scan

    run_venusian_scan()


@app.command("extract")
def extract(process: str):
    """Extract .pot file for a process"""
    pot_path = service_i18n.extract_messages_for_process(process)
    typer.echo(f"Extracted all forms & BPMN in {process} → {pot_path}")


@app.command("extract-all")
def extract_all():
    """Extract .pot files for all processes"""
    for name in workflow_providers.iter_workflow_names():
        pot_path = service_i18n.extract_messages_for_process(name)
        typer.echo(f"Extracted {name} → {pot_path}")


@app.command("update")
def update(process: str, locale: str):
    """Update or create .po file for a process"""
    po_path = service_i18n.update_process(process, locale)
    typer.echo(f"Updated catalog: {po_path}")


@app.command("update-all")
def update_all(locale: str):
    """Update all .po catalogs for a locale in all processes"""
    for name in workflow_providers.iter_workflow_names():
        po_path = service_i18n.update_process(name, locale)
        typer.echo(f"Updated {name} → {po_path}")


def _field_messages(fields: Sequence[FieldDef]) -> list[str]:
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


@app.command("extract-catalog")
def extract_catalog(catalog_id: str):
    """Extract the .pot of a registered catalog from the data sources and pages that name it"""
    try:
        pot_path = i18n.write_catalog_template(catalog_id, catalog_messages(catalog_id))
    except KeyError as error:
        raise typer.BadParameter(error.args[0])
    typer.echo(f"Extracted {catalog_id} → {pot_path}")


@app.command("update-catalog")
def update_catalog(catalog_id: str, locale: str):
    """Update or create the .po file of a registered catalog for a locale"""
    try:
        po_path = i18n.update_registered_catalog(catalog_id, locale)
    except KeyError as error:
        raise typer.BadParameter(error.args[0])
    typer.echo(f"Updated catalog: {po_path}")


if __name__ == "__main__":
    app()
