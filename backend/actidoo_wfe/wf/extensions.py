# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""What an extension imports to define pages, data sources and projections."""

from actidoo_wfe.wf.service_data_sources import ActionDef, FieldDef, Resources, register_data_source, requires_role
from actidoo_wfe.wf.service_pages import Page, Selection, course, page_entry, record_overview, register_area, register_page, workflow_start_entry
from actidoo_wfe.wf.service_projections import register_projection
from actidoo_wfe.wf.types import TimelineItem, UserRepresentation, WorkflowInstanceState

__all__ = [
    "ActionDef",
    "FieldDef",
    "Page",
    "Resources",
    "Selection",
    "TimelineItem",
    "UserRepresentation",
    "WorkflowInstanceState",
    "course",
    "page_entry",
    "record_overview",
    "register_area",
    "register_data_source",
    "register_page",
    "register_projection",
    "requires_role",
    "workflow_start_entry",
]
