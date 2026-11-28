# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""The workflow module of CustomerOnboarding: what its service task does."""

from __future__ import annotations

from actidoo_wfe.wf.service_task_helper import ServiceTaskHelper


def service_name_onboarding(sth: ServiceTaskHelper) -> None:
    """Show the customer wherever the onboarding is listed: as the subtitle of the workflow instance."""
    sth.set_workflow_instance_subtitle(sth.task_data.get("company"))
