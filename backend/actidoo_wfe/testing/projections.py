# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Helpers to test projections: do at once what the engine does in the background."""

from sqlalchemy.orm import Session

from actidoo_wfe.wf import service_projections


def update_projections(db: Session) -> dict[str, int]:
    """Bring every registered projection up to date, as the background work does.

    Call it after the workflow instances of a test are stored, then read the
    tables of the projection::

        workflow.user("clerk").submit(task_data={"amount": 42.5}, workflow_instance_id=instance_id)
        assert update_projections(db) == {"published": 1}
        assert db.scalar(select(ExpenseFact.amount)) == 42.5

    Returns how many updates ended in which way, such as ``published`` or
    ``failed``. Use the fixture ``isolated_projection_registry`` if the test
    registers projections of its own.
    """
    service_projections.sync_projections(db)
    return service_projections.sweep(db)
