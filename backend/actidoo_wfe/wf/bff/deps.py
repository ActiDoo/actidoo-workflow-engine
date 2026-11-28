# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import uuid
from typing import Annotated

from fastapi import Depends, Request

from actidoo_wfe.wf.constants import BFF_CLIENT_VERSION_HEADER, BFF_CLIENT_VERSION_IGNORE, BFF_CONTRACT_VERSION
from actidoo_wfe.wf.exceptions import ClientVersionMismatchError
from actidoo_wfe.wf.models import WorkflowUser
from actidoo_wfe.wf.service_user import resolve_current_user as get_user


def require_matching_client_version(request: Request):
    """Refuse a bundle whose BFF contract version is not exactly ours (ADR 011).

    A stale tab that survived a deploy would otherwise keep submitting against a
    contract it does not speak - for dynamic lists that means silently
    index-merged rows (ADR 010). Listed FIRST in the BFF routers' dependencies so
    it answers before the role check: a stale tab whose session also expired must
    see the version error, not a 401 that sends it into a login redirect.
    """
    raw = request.headers.get(BFF_CLIENT_VERSION_HEADER)
    if isinstance(raw, str) and raw.strip().lower() == BFF_CLIENT_VERSION_IGNORE:
        return

    try:
        client_version = int(raw)
    except (TypeError, ValueError):
        raise ClientVersionMismatchError(client_version=None)

    if client_version != BFF_CONTRACT_VERSION:
        raise ClientVersionMismatchError(client_version=client_version)


def get_user_id(user: Annotated[WorkflowUser, Depends(get_user)]) -> uuid.UUID:
    return user.id
