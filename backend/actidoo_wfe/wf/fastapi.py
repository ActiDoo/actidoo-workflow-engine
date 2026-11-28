# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from fastapi import APIRouter

import actidoo_wfe.wf.api.routes as api_routes
import actidoo_wfe.wf.bff.bff_admin as api_bff_admin
import actidoo_wfe.wf.bff.bff_user as api_bff_user

router = APIRouter()

router.include_router(api_bff_user.router, prefix="/bff/user")
router.include_router(api_bff_user.pages_router, prefix="/bff/user")
router.include_router(api_bff_user.page_downloads_router, prefix="/bff/user")
router.include_router(api_bff_admin.router, prefix="/bff/admin")
router.include_router(api_bff_admin.projections_router, prefix="/bff/admin")
router.include_router(api_routes.router, prefix="/api/v1")
