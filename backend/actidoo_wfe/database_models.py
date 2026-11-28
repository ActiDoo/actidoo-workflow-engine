# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import importlib

from actidoo_wfe.helpers.modules import import_submodules


# We need to import all models here, to make them known to alembic
def load_all_models():
    import_submodules("actidoo_wfe.wf.models")
    import_submodules("actidoo_wfe.async_scheduling")
    import_submodules("actidoo_wfe.session")
    import_submodules("actidoo_wfe.cache")


def create_views(engine):
    """Database views cannot come from ``create_all`` or a migration alone: a fresh
    database is built from the models and only stamped. So they are created, or
    replaced by their current definition, whenever the migrations have run.

    Named by string like the models above, so the database layer imports no module."""
    importlib.import_module("actidoo_wfe.wf.read_views_definition").create_workflow_views(engine)
