# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Completion dates of a task that runs several times in a rework cycle.

``Form010_Request`` is sent back from ``Form020_Review`` as often as the tester
likes. After approval the report shows when the first and the last run of the
request were completed.
"""

from actidoo_wfe.wf.service_task_helper import ServiceTaskHelper

REQUEST = "Form010_Request"


def service_report_completion(sth: ServiceTaskHelper):
    sth.set_task_data(
        {
            "first_day": sth.get_task_completion_day(REQUEST),
            "first_datetime": sth.get_task_completion_datetime(REQUEST),
            "last_day": sth.get_task_completion_day(REQUEST, occurrence="last"),
            "last_datetime": sth.get_task_completion_datetime(REQUEST, occurrence="last"),
        }
    )
