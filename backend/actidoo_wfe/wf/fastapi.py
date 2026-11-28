# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from fastapi import APIRouter

import actidoo_wfe.wf.api.routes as api_routes
import actidoo_wfe.wf.bff.bff_admin as api_bff_admin
import actidoo_wfe.wf.bff.bff_user as api_bff_user
from actidoo_wfe.wf.bff import bff_admin_projections, bff_user_pages

router = APIRouter()

router.include_router(router=api_bff_user.router, prefix="/wfe/bff/user")
router.include_router(router=api_bff_admin.router, prefix="/wfe/bff/admin")
router.include_router(router=api_routes.router, prefix="/wfe/api/v1")

router.include_router(bff_user_pages.router, prefix="/pages/bff/user")
router.include_router(bff_user_pages.downloads, prefix="/pages/bff/user")
router.include_router(bff_admin_projections.router, prefix="/data/bff/admin")
