# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH


def trip(title, amount, category, *, receipt=None, **fields):
    item = {"expense_date": "2026-05-12", "item_description": title, "line_amount": amount, "category": category}
    if receipt:
        item["receipt"] = receipt
    return {"title": title, "trip_start": "2026-05-12", "trip_end": "2026-05-14", "line_items": [item], **fields}
