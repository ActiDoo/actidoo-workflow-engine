# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Store and read data-model versions and their attachments."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import Table, event, select, tuple_
from sqlalchemy.orm import Session, contains_eager, joinedload

from actidoo_wfe.storage import FileContent, get_file_content
from actidoo_wfe.wf.models import DataModelFile, DataModelMixin, VersionedMixin, WorkflowAttachment
from actidoo_wfe.wf.registry_data_model import data_model_registry

log = logging.getLogger(__name__)


def current_versions(db: Session, table: Table, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    columns = table.c
    query = select(columns.id, columns.version).where(columns.id.in_(ids), columns.is_current.is_(True))
    return {row.id: row.version for row in db.execute(query)}


def record_files(db: Session, model_name: str, versions: list[tuple[uuid.UUID, int]], fields: list[str]) -> dict[tuple[uuid.UUID, int], dict[str, list[dict]]]:
    """Return the file references in the requested fields and versions, in attachment order."""
    if not versions or not fields:
        return {}
    links = select(DataModelFile).options(joinedload(DataModelFile.attachment)).where(
        DataModelFile.model_name == model_name,
        tuple_(DataModelFile.row_id, DataModelFile.row_version).in_(versions),
        DataModelFile.field_name.in_(fields),
    ).order_by(DataModelFile.position)
    result: dict[tuple[uuid.UUID, int], dict[str, list[dict]]] = {}
    for link in db.scalars(links):
        result.setdefault((link.row_id, link.row_version), {}).setdefault(link.field_name, []).append(
            {"id": str(link.workflow_attachment_id), "hash": link.attachment.hash, "filename": link.filename, "mimetype": link.mimetype},
        )
    return result


def record_file(db: Session, model_name: str, record_id: uuid.UUID, version: int, file_hash: str, fields: list[str]) -> FileContent | None:
    """Read an attachment linked to a requested field of this record version."""
    link = db.scalar(
        select(DataModelFile)
        .join(DataModelFile.attachment)
        .options(contains_eager(DataModelFile.attachment))
        .where(
            DataModelFile.model_name == model_name,
            DataModelFile.row_id == record_id,
            DataModelFile.row_version == version,
            DataModelFile.field_name.in_(fields),
            WorkflowAttachment.hash == file_hash,
        )
        .limit(1)
    )
    if link is None or link.attachment.file is None:
        return None
    return FileContent(link.filename, link.mimetype or link.attachment.mimetype, get_file_content(link.attachment.file.file_id))


def store_data_model_file(
    db: Session,
    *,
    model_name: str,
    row_id: uuid.UUID,
    row_version: int,
    field_name: str,
    attachment_id: uuid.UUID,
    filename: str,
    mimetype: str | None,
    position: int,
) -> DataModelFile:
    """Link one attachment to a field of one row version.

    Calling it twice for the same link is fine: the existing row is returned.
    """
    obj = db.execute(
        select(DataModelFile).where(
            DataModelFile.model_name == model_name,
            DataModelFile.row_id == row_id,
            DataModelFile.row_version == row_version,
            DataModelFile.field_name == field_name,
            DataModelFile.workflow_attachment_id == attachment_id,
        ),
    ).scalar()

    if not obj:
        obj = DataModelFile(
            model_name=model_name,
            row_id=row_id,
            row_version=row_version,
            field_name=field_name,
            workflow_attachment_id=attachment_id,
            filename=filename,
            mimetype=mimetype,
            position=position,
        )
        db.add(obj)

    return obj


def delete_data_model_files_for_row(
    db: Session,
    model_name: str,
    row_id: uuid.UUID,
    row_version: int,
    field_name: str | None = None,
):
    """Remove the file links of one row version, or only those of one field.

    Deletes through the ORM (select, then ``session.delete``) instead of a bulk
    DELETE, so the running flush picks the deletions up.
    """
    stmt = select(DataModelFile).where(
        DataModelFile.model_name == model_name,
        DataModelFile.row_id == row_id,
        DataModelFile.row_version == row_version,
    )
    if field_name is not None:
        stmt = stmt.where(DataModelFile.field_name == field_name)
    for obj in db.execute(stmt).scalars():
        db.delete(obj)


def copy_data_model_files_forward(
    db: Session,
    model_name: str,
    row_id: uuid.UUID,
    from_version: int,
    to_version: int,
    except_fields: set[str],
):
    """Give a new row version the file links of an older version, but for ``except_fields``."""
    sources = db.execute(
        select(DataModelFile).where(
            DataModelFile.model_name == model_name,
            DataModelFile.row_id == row_id,
            DataModelFile.row_version == from_version,
            DataModelFile.field_name.not_in(except_fields),
        ),
    ).scalars()
    for src in sources:
        store_data_model_file(
            db,
            model_name=model_name,
            row_id=row_id,
            row_version=to_version,
            field_name=src.field_name,
            attachment_id=src.workflow_attachment_id,
            filename=src.filename,
            mimetype=src.mimetype,
            position=src.position,
        )


# Models assign the row version before this service materializes its file links during flush.
# Per-Session scratch (SQLAlchemy's official place for caller state) holding the
# pending file intents, keyed by the row's Python identity because its primary
# key is not assigned until flush.
_INTENT_KEY = "_dm_file_intents"


def record_file_intent(db: Session, row, field_name: str, files) -> None:
    """Record that *row*'s ``file`` field *field_name* should reference *files*.

    *files* is one upload ref or a list of them, as they appear in ``task_data``
    ({id, hash, filename, mimetype}). An empty list is a "clear this field"
    sentinel that suppresses version copy-forward. Materialized at flush.
    """
    refs = files if isinstance(files, list) else [files]
    intents = db.info.setdefault(_INTENT_KEY, {})
    # Keyed by Python identity (the PK is not yet assigned); the row object is kept
    # so the materializer can act on a persistent row even if no column changed.
    intents.setdefault(id(row), []).append((row, field_name, [_as_ref(r) for r in refs]))


def _as_ref(ref) -> dict:
    """Normalize an upload ref (dict or UploadedAttachmentRepresentation) to a dict."""
    if isinstance(ref, dict):
        return ref
    return {
        "id": getattr(ref, "id", None),
        "hash": getattr(ref, "hash", None),
        "filename": getattr(ref, "filename", None),
        "mimetype": getattr(ref, "mimetype", None),
    }


def _attachment_id(ref: dict) -> uuid.UUID | None:
    raw = ref.get("id")
    if raw is None:
        return None
    if isinstance(raw, uuid.UUID):
        return raw
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError):
        return None


def _row_version(obj) -> int | None:
    if isinstance(obj, VersionedMixin):
        return obj.version  # assigned by _assign_versions; None only if ordering broke
    return 0


@event.listens_for(Session, "before_flush")
def _materialize_data_model_files(session: Session, flush_context, instances) -> None:
    """Turn recorded file intents (and version copy-forward) into ``data_model_files`` rows."""

    def in_scope(obj) -> bool:
        # On a partial flush (session.flush(objects=...)) only act on those objects,
        # so a file row never flushes ahead of the row it belongs to.
        return isinstance(obj, DataModelMixin) and (instances is None or obj in instances)

    new_rows = [o for o in session.new if in_scope(o)]
    deleted_rows = [o for o in session.deleted if in_scope(o)]
    intents: dict = session.info.get(_INTENT_KEY) or {}
    if not (new_rows or deleted_rows or intents):
        return

    # Per-row fields the author set explicitly (so auto copy-forward skips them).
    specified_by_row: dict[int, set[str]] = {}

    with session.no_autoflush:
        # Explicit attach_files/clear_files. Driven by the intents (not session.new/
        # dirty), so a file-only change on a persistent row materializes too.
        for entries in intents.values():
            row = entries[0][0]
            if not in_scope(row):
                continue
            descriptors = data_model_registry.descriptors_for_class(type(row))
            if not descriptors:
                continue
            # Non-versioned new rows reach here with id unset (their column default
            # has not fired yet); front-load it so the file rows get the real PK.
            if row.id is None:
                row.id = uuid.uuid4()
            version = _row_version(row)
            if version is None:
                log.warning(
                    "data-model row %s flushed without an assigned version; file refs deferred",
                    type(row).__name__,
                )
                continue
            specified_by_row[id(row)] = {field_name for (_r, field_name, _refs) in entries}
            for descriptor in descriptors:
                for _r, field_name, refs in entries:
                    # Replace this field's files for this version.
                    delete_data_model_files_for_row(
                        session,
                        model_name=descriptor.name,
                        row_id=row.id,
                        row_version=version,
                        field_name=field_name,
                    )
                    for position, ref in enumerate(refs):
                        attachment_id = _attachment_id(ref)
                        if attachment_id is None:
                            continue
                        store_data_model_file(
                            session,
                            model_name=descriptor.name,
                            row_id=row.id,
                            row_version=version,
                            field_name=field_name,
                            attachment_id=attachment_id,
                            filename=ref.get("filename") or "",
                            mimetype=ref.get("mimetype"),
                            position=position,
                        )

        # Auto copy-forward: for a new version, carry over file fields the author
        # did not touch (mirrors the old receipt=current.receipt).
        for row in new_rows:
            if not isinstance(row, VersionedMixin):
                continue
            version = _row_version(row)
            if version is None or version <= 1:
                continue
            specified = specified_by_row.get(id(row), set())
            for descriptor in data_model_registry.descriptors_for_class(type(row)):
                copy_data_model_files_forward(
                    session,
                    model_name=descriptor.name,
                    row_id=row.id,
                    from_version=version - 1,
                    to_version=version,
                    except_fields=specified,
                )

        # Hard-deleted rows: drop their file rows so they do not pin attachments forever.
        for row in deleted_rows:
            version = _row_version(row) or 0
            for descriptor in data_model_registry.descriptors_for_class(type(row)):
                delete_data_model_files_for_row(
                    session,
                    model_name=descriptor.name,
                    row_id=row.id,
                    row_version=version,
                )

    session.info.pop(_INTENT_KEY, None)


@event.listens_for(Session, "after_rollback")
def _clear_file_intents(session: Session) -> None:
    """Drop any unmaterialized intents when the transaction rolls back."""
    session.info.pop(_INTENT_KEY, None)
