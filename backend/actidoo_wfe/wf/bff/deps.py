# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import uuid
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from actidoo_wfe.database import get_db
from actidoo_wfe.i18n import extract_primary_locale
from actidoo_wfe.wf.constants import BFF_CLIENT_VERSION_HEADER, BFF_CLIENT_VERSION_IGNORE, BFF_CONTRACT_VERSION
from actidoo_wfe.wf.cross_context.imports import get_login_state
from actidoo_wfe.wf.exceptions import ClientVersionMismatchError
from actidoo_wfe.wf.models import WorkflowUser
from actidoo_wfe.wf.service_user import resolve_current_user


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


def get_user(request: Request, db: Annotated[Session, Depends(get_db)]) -> WorkflowUser:
    return resolve_current_user(db, get_login_state(request=request), extract_primary_locale(request.headers.get("accept-language", "")))


def get_user_id(user: Annotated[WorkflowUser, Depends(get_user)]) -> uuid.UUID:
    return user.id
