# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import typer

from actidoo_wfe.wf import providers as workflow_providers
from actidoo_wfe.wf import service_i18n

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


if __name__ == "__main__":
    app()
