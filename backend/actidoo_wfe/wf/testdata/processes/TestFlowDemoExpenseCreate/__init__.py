# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from actidoo_wfe.wf.service_task_helper import ServiceTaskHelper
from actidoo_wfe.wf.testdata.demo_expenses import persist_trip, validate_receipt_total, validate_trip

DATA_MODELS = ["DemoExpense", "DemoTripItem", "DemoTripPeriod"]


def service_demo_persist_create(sth: ServiceTaskHelper):
    persist_trip(sth, correction=False)


__all__ = ["DATA_MODELS", "validate_receipt_total", "validate_trip", "service_demo_persist_create"]
