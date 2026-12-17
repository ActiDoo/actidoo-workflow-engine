# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Dev/test-only workflow fixtures and data models.

This package bundles the engine's own ``TestFlow*`` / ``Feel*`` workflows
(``processes/``) and their demo data models (``datamodels/``). They exist for
local development and the test suite; they are activated only when
``settings.show_test_workflows`` is on and are **excluded from the production
wheel** (see ``[tool.setuptools.packages.find].exclude`` in ``pyproject.toml``).

Demo modules check ``settings.show_test_workflows`` before registering their
declarations. Keep ``test_`` out of their names because Venusian skips test
modules.
"""
