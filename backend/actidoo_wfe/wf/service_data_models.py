# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Read the storage, versions and files of registered data models."""

import importlib
import logging
import uuid
from functools import lru_cache

from sqlalchemy import Table, select
from sqlalchemy.orm import Session

import actidoo_wfe.wf.providers as workflow_providers
from actidoo_wfe.storage import FileContent, get_file_content
from actidoo_wfe.wf.repository_data_model import find_data_model_file_by_hash, find_data_model_files_for_rows

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _model_to_workflows(workflow_names: tuple[str, ...]) -> dict[str, list[str]]:
    """Import every workflow module and group workflows by the models they declare.

    The sorted workflow-name set is the cache key: the scan imports every workflow
    module (to read its ``DATA_MODELS``), so it reruns only when the set of
    workflows changes (e.g. provider reload); ``maxsize=1`` keeps just the current
    set. Note the scope: a change to a workflow's ``DATA_MODELS`` *without* a
    change to the workflow-name set does not invalidate — irrelevant in production
    (static modules), only a concern under dev hot-reload of an existing workflow.
    """
    mapping: dict[str, list[str]] = {}
    for name in workflow_names:
        module_path = workflow_providers.get_workflow_module_path(name)
        if not module_path:
            continue
        try:
            module = importlib.import_module(module_path)
        except Exception:
            log.warning("Could not import workflow module %s for data-model reverse scan", module_path, exc_info=True)
            continue
        for model_name in getattr(module, "DATA_MODELS", None) or []:
            mapping.setdefault(model_name, []).append(name)
    return mapping


def workflows_using_model(model_name: str) -> list[str]:
    """Names of workflows that declare *model_name* in their module-level ``DATA_MODELS``.

    The reverse of the per-workflow ``DATA_MODELS`` allow-list: every process that
    reads or writes a given data model.
    """
    workflow_names = tuple(sorted(workflow_providers.iter_workflow_names()))
    return list(_model_to_workflows(workflow_names).get(model_name, []))


def current_versions(db: Session, table: Table, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    columns = table.c
    query = select(columns.id, columns.version).where(columns.id.in_(ids), columns.is_current.is_(True))
    return {row.id: row.version for row in db.execute(query)}


def record_files(db: Session, model_name: str, versions: list[tuple[uuid.UUID, int]], fields: list[str]) -> dict[tuple[uuid.UUID, int], dict[str, list[dict]]]:
    result: dict[tuple[uuid.UUID, int], dict[str, list[dict]]] = {}
    if fields and versions:
        for file in find_data_model_files_for_rows(db, model_name, versions, fields):
            result.setdefault((file.row_id, file.row_version), {}).setdefault(file.field_name, []).append(
                {"id": str(file.workflow_attachment_id), "hash": file.attachment.hash, "filename": file.filename, "mimetype": file.mimetype},
            )
    return result


def record_file(db: Session, model_name: str, record_id: uuid.UUID, version: int, file_hash: str, fields: list[str]) -> FileContent | None:
    file = find_data_model_file_by_hash(db, model_name, record_id, version, file_hash, fields)
    if file is None or file.attachment.file is None:
        return None
    return FileContent(file.filename, file.mimetype or file.attachment.mimetype, get_file_content(file.attachment.file.file_id))
