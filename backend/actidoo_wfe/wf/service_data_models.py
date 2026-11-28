# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Register data models and store their records, versions and attachments."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

import venusian
from sqlalchemy import Table, event, select, tuple_
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session, contains_eager, joinedload

from actidoo_wfe.storage import FileContent, get_file_content
from actidoo_wfe.wf.exceptions import DataModelNotFoundError
from actidoo_wfe.wf.models import DataModelFile, DataModelMixin, VersionedMixin, WorkflowAttachment, WorkflowManagedMixin

log = logging.getLogger(__name__)


# eq=False keeps object-identity ``__eq__``/``__hash__``: descriptors are
# registry-managed singletons, and identity is the semantics callers rely on.
@dataclass(frozen=True, eq=False)
class DataModelDescriptor:
    name: str
    model_class: type
    namespace: str
    # Whether the model is versioned (``VersionedMixin``): drives head selection
    # (``is_current``) and the version-chain endpoint. Non-versioned models have a
    # single row per ``id`` and no history.
    is_versioned: bool = False


class DataModelRegistry:
    def __init__(self) -> None:
        self._models: dict[str, DataModelDescriptor] = {}

    def register(self, descriptor: DataModelDescriptor) -> None:
        existing = self._models.get(descriptor.name)
        if existing is not None:
            if existing.model_class is descriptor.model_class:
                return  # dedup
            raise ValueError(
                f"Data model '{descriptor.name}' already registered with a different model class (existing: {existing.model_class.__name__}, new: {descriptor.model_class.__name__})",
            )
        self._models[descriptor.name] = descriptor
        log.debug("Registered data model %r (namespace=%s, table=%s)", descriptor.name, descriptor.namespace, getattr(descriptor.model_class, "__tablename__", "?"))

    def get(self, name: str) -> DataModelDescriptor:
        try:
            return self._models[name]
        except KeyError:
            raise DataModelNotFoundError(
                f"Data model '{name}' is not registered. Available: {sorted(self._models)}",
            ) from None

    def list_names(self) -> list[str]:
        return sorted(self._models)

    def list_models(self) -> list[DataModelDescriptor]:
        return list(self._models.values())

    def descriptors_for_class(self, model_class: type) -> list[DataModelDescriptor]:
        """All descriptors registered for exactly this class (identity match).

        A class may be registered under several names; subclasses are excluded.
        Used by the data-model file materializer to resolve a row's registered
        name(s) at flush time.
        """
        return [d for d in self._models.values() if d.model_class is model_class]

    def name_for_class(self, model_class: type) -> str | None:
        """The registered name of *model_class*, or ``None`` if unregistered.

        When a class is registered under several names the first is returned;
        file fields are model-scoped, so the common single-registration case is
        unambiguous.
        """
        descriptors = self.descriptors_for_class(model_class)
        return descriptors[0].name if descriptors else None

    def clear(self) -> None:
        self._models.clear()


data_model_registry = DataModelRegistry()


def create_registered_data_model_tables(engine) -> None:
    """Create the DB tables of all currently registered data models (idempotent).

    Used for dev/test only: bundled demo data models (under ``wf/testdata``) have
    no Alembic migration, and the main ``create_all`` runs before the venusian
    scan registers them. Real extension models ship their own migrations and are
    a no-op here thanks to ``checkfirst=True``. Callers must gate this on
    ``settings.show_test_workflows`` so it never runs in production.
    """
    for descriptor in data_model_registry.list_models():
        descriptor.model_class.__table__.create(bind=engine, checkfirst=True)


def register_data_model(*, name: str):
    """Decorator to register a data model class.

    Usage::

        @register_data_model(name="OrderApproval")
        class OrderApproval(AcmeModel):
            _ext_table = "order_approval"
            ...

    The model stores records. Who reads them is decided by the data sources
    that deliver them (``actidoo_wfe.wf.service_data_sources.register_data_source``).
    """

    def decorator(model_class: type) -> type:
        if issubclass(model_class, WorkflowManagedMixin):
            # ``title`` is the reserved record title from WorkflowManagedMixin. A
            # model declaring its own ``title`` column wins via MRO and silently
            # shadows it (different type/length, not projected/searched as
            # intended) — fail fast at registration instead.
            title_col = sa_inspect(model_class).columns["title"]
            if not title_col.info.get("wfe_reserved_title"):
                raise TypeError(
                    f"Data model '{name}': {model_class.__name__} declares its own 'title' column, "
                    f"which shadows the reserved record title from WorkflowManagedMixin (String(200), "
                    f"nullable). Remove the model's own column and write the mixin's 'title' "
                    f"instead, or rename the business column.",
                )

        namespace = getattr(model_class, "_ext_namespace", "")
        descriptor = DataModelDescriptor(
            name=name,
            model_class=model_class,
            namespace=namespace,
            is_versioned=issubclass(model_class, VersionedMixin),
        )

        def callback(scanner, _name, _ob):
            data_model_registry.register(descriptor)

        venusian.attach(model_class, callback)
        data_model_registry.register(descriptor)
        return model_class

    return decorator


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
