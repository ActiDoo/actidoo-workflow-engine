# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List

import venusian
from sqlalchemy import inspect as sa_inspect

from actidoo_wfe.wf.exceptions import DataModelNotFoundError
from actidoo_wfe.wf.models import VersionedMixin, WorkflowManagedMixin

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
        self._models: Dict[str, DataModelDescriptor] = {}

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

    def list_names(self) -> List[str]:
        return sorted(self._models)

    def list_models(self) -> List[DataModelDescriptor]:
        return list(self._models.values())

    def descriptors_for_class(self, model_class: type) -> List[DataModelDescriptor]:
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
    that deliver them (``actidoo_wfe.wf.registry_data_source.register_data_source``).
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


# Importing the registry is the one thing every data-model definition does (the
# decorator and sth.get_model both live off it), so importing the file
# materializer here makes its before_flush listener present in every process that
# can write data-model rows. ``models`` is imported at the top of this module, so
# ``_assign_versions`` registers before the materializer — the ordering its
# (id, version) read depends on.
import actidoo_wfe.wf.data_model_files  # noqa: E402,F401
