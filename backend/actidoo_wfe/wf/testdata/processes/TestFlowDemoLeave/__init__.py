# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

from actidoo_wfe.i18n import translate_label
from actidoo_wfe.wf.validation_task_helper import ValidationTaskHelper


def validate_leave_end(vth: ValidationTaskHelper) -> None:
    start = vth.form_data.get("leave_start")
    if isinstance(start, str) and isinstance(vth.value, str) and vth.value < start:
        vth.raise_error(translate_label("Leave must end on or after its first day.", "demo_pages", vth.locale))
