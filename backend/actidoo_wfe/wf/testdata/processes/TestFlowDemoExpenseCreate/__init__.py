# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from actidoo_wfe.wf.service_task_helper import ServiceTaskHelper
from actidoo_wfe.wf.testdata.demo_expenses import persist_trip, validate_trip

DATA_MODELS = ["DemoTravelExpenseClaim", "DemoTravelExpenseClaimItem"]


def service_demo_persist_create(sth: ServiceTaskHelper):
    persist_trip(sth, correction=False)


__all__ = ["DATA_MODELS", "service_demo_persist_create", "validate_trip"]
