# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Commands about projections, for operators and for developers of a projection."""

import dataclasses
import json
import uuid
from typing import Annotated

import typer

from actidoo_wfe import database
from actidoo_wfe.settings import settings
from actidoo_wfe.wf import repository_projection, service_projections
from actidoo_wfe.wf.exceptions import ProjectionNotFoundError
from actidoo_wfe.wf.service_projections import projection_registry
from actidoo_wfe.wf.types import ProjectionDescriptor

# The developer CLI mounts these commands as ``python -m actidoo_wfe.cli projections``.
app = typer.Typer(help="Inspect and repair projections")


@app.callback()
def _prepare() -> None:
    """Connect to the database and fill the registries before any command runs.

    Mirrors the start of the application, which the CLI runs without: extensions
    register their projections when the scan imports them.
    """
    from actidoo_wfe.venusian_scan import run_venusian_scan

    database.setup_db(settings)
    run_venusian_scan()


def _registered(name: str) -> ProjectionDescriptor:
    try:
        return projection_registry.get(name)
    except ProjectionNotFoundError as error:
        raise typer.BadParameter(error.args[0])


@app.command("status")
def status(as_json: Annotated[bool, typer.Option("--json", help="One JSON object per projection, for monitoring.")] = False):
    """Show every projection: its revision, what is waiting, what failed and how far its rebuild is"""
    projections = service_projections.overview(database.SessionLocal())
    if as_json:
        typer.echo(json.dumps([dataclasses.asdict(projection) for projection in projections], default=str))
        return
    for projection in projections:
        rebuild = f", rebuilt {projection.rebuilt} of {projection.instances}" if projection.status == repository_projection.REBUILDING else ""
        waiting = f", oldest since {projection.oldest_pending_since}" if projection.oldest_pending_since else ""
        typer.echo(
            f"{projection.name} ({projection.workflow}, revision {projection.revision}): {projection.status}{rebuild}; "
            f"{projection.pending} pending{waiting}; {projection.failed} failed; last success {projection.last_success_at or 'never'}"
        )


@app.command("failures")
def failures(projection: str, limit: Annotated[int, typer.Option(help="The most failures to list, the latest first.")] = 50):
    """List the workflow instances for which a projection gave up, with the error of the last attempt"""
    for failed in repository_projection.latest_failures(database.SessionLocal(), _registered(projection).name, limit):
        typer.echo(f"{failed.workflow_instance_id}  {failed.attempts} attempts, last at {failed.last_attempt_at}: {failed.error}")


@app.command("retry")
def retry(projection: str, instance: Annotated[uuid.UUID | None, typer.Option(help="Only this workflow instance.")] = None):
    """Give the updates that gave up their attempts back: of one workflow instance, or of all"""
    retried = repository_projection.retry(database.SessionLocal(), _registered(projection).name, instance)
    typer.echo(f"{retried} update(s) will be tried again")


@app.command("rebuild")
def rebuild(projection: str):
    """Have the rows of a projection built anew for every workflow instance"""
    started = repository_projection.request_rebuild(database.SessionLocal(), _registered(projection).name)
    typer.echo("Rebuild requested" if started else "A rebuild is under way already")


@app.command("check")
def check(projection: str):
    """Run a projection for every instance of its workflow without writing anything"""
    checked, failed = service_projections.check(database.SessionLocal(), _registered(projection))
    for instance_id, error in failed:
        typer.echo(f"{instance_id}  {error}")
    typer.echo(f"{checked} workflow instance(s) checked, {len(failed)} failed")
    if failed:
        raise typer.Exit(1)
