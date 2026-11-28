# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 ActiDoo GmbH

"""Helpers to test pages: render a page as one user and look at what it shows."""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from actidoo_wfe.wf import service_application
from actidoo_wfe.wf.types_data_source import AggregateResponse, RecordsResponse
from actidoo_wfe.wf.types_page import Block, PageResponse


def _with_nested(blocks: list[Block]) -> Iterator[Block]:
    """The blocks in the order they are drawn, including those inside columns and expanders."""
    for block in blocks:
        yield block
        if block.type == "columns":
            for column in block.columns:
                yield from _with_nested(column)
        elif block.type == "expander":
            yield from _with_nested(block.blocks)


@dataclass(frozen=True)
class RenderedPage:
    """A page as one user gets it."""

    response: PageResponse
    db: Session
    user_id: uuid.UUID

    @property
    def blocks(self) -> list[Block]:
        return self.response.blocks

    def block(self, key: str) -> Block:
        """The input or table with this key, also inside columns."""
        for block in _with_nested(self.blocks):
            if getattr(block, "key", None) == key:
                return block
        raise KeyError(f"Page '{self.response.name}' has no block with the key '{key}'")

    def of_type(self, block_type: str) -> list[Block]:
        """The blocks of this type in the order they are drawn, also inside columns."""
        return [block for block in _with_nested(self.blocks) if block.type == block_type]

    def aggregate(self, block: Block) -> AggregateResponse:
        """What a key figure or a chart shows, fetched as the client does.

        ``block`` is the key figure or the chart, for example from ``of_type``::

            (open_claims,) = page.of_type("key_figure")
            assert page.aggregate(open_claims).groups[0].value == 3
        """
        return service_application.get_page_aggregate(
            db=self.db,
            user_id=self.user_id,
            page_name=self.response.name,
            source_name=block.source,
            params=block.params,
            measure=block.measure,
            field=block.field,
            group_by=getattr(block, "group_by", None),
            bucket=getattr(block, "bucket", None),
        )

    def records(self, key: str, **query: str | int) -> RecordsResponse:
        """The records the table with this key shows, fetched as the client does.

        ``query`` changes what the table asks for, for example ``offset=20``,
        ``search="lunch"`` or ``f_status="open"``.
        """
        table = self.block(key)
        asked = {"limit": table.page_size, **({"sort": table.sort} if table.sort else {}), **query}
        return service_application.list_page_records(
            db=self.db,
            user_id=self.user_id,
            page_name=self.response.name,
            source_name=table.source,
            params=table.params,
            query_params=QueryParams({name: str(value) for name, value in asked.items()}),
        )


def render_page(db: Session, page_name: str, user_id: uuid.UUID, /, **values: str) -> RenderedPage:
    """Render a registered page for a user, as a request for the page does.

    ``values`` are the inputs and selections that the address of the page would
    carry, by the key of their block::

        page = render_page(db, "open_orders", user.id, status="running")
        assert page.block("status").value == "running"
        assert [record.data["title"] for record in page.records("orders").ITEMS] == ["Order 17"]

    A page that does not exist for the user raises ``PageNotFoundError``.
    """
    return RenderedPage(response=service_application.render_page(db=db, user_id=user_id, page_name=page_name, values=values), db=db, user_id=user_id)
