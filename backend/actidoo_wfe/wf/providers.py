# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

from __future__ import annotations

import functools
import importlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, List, Optional, Protocol, Sequence, Tuple

import venusian

from actidoo_wfe.helpers.modules import env_from_module
from actidoo_wfe.wf.constants import BPMN_DIRECTORY

log = logging.getLogger(__name__)


class WorkflowProvider(Protocol):
    """Lightweight protocol describing workflow providers."""

    name: str
    priority: int

    def iter_workflow_names(self) -> Iterable[str]: ...

    def get_workflow_directory(self, workflow_name: str) -> Optional[Path]: ...

    def iter_directories(self) -> Iterable[Path]: ...

    def get_module_path(self, workflow_name: str) -> Optional[str]: ...


@dataclass(eq=False)
class FileSystemWorkflowProvider:
    """Provider exposing workflows from a directory on disk."""

    base_path: Path
    name: str = "builtin"
    priority: int = 0
    module_base: Optional[str] = "actidoo_wfe.wf.testdata.processes"

    def iter_workflow_names(self) -> Iterable[str]:
        for directory in self.iter_directories():
            yield directory.name

    def iter_directories(self) -> Iterable[Path]:
        if not self.base_path.exists():
            return []
        # A workflow directory is identified by at least one .bpmn file directly in it.
        # This filters out unrelated subdirs (e.g. __pycache__, asset folders) that may
        # live next to real workflows in shared filesystem layouts.
        return [path for path in self.base_path.iterdir() if path.is_dir() and any(path.glob("*.bpmn"))]

    def get_workflow_directory(self, workflow_name: str) -> Optional[Path]:
        candidate = self.base_path / workflow_name
        return candidate if candidate.exists() else None

    def get_module_path(self, workflow_name: str) -> Optional[str]:
        if not self.module_base:
            return None
        return f"{self.module_base}.{workflow_name}"


@dataclass
class WorkflowProviderRegistry:
    """Collects installed workflow providers (built-in + venusian-registered) and resolves workflows."""

    providers: List[WorkflowProvider] = field(default_factory=list)

    def __post_init__(self) -> None:
        from actidoo_wfe.settings import settings

        if settings.show_test_workflows:
            builtin = FileSystemWorkflowProvider(base_path=BPMN_DIRECTORY)
            self.providers = self._sort_providers([builtin])

    def reload(self) -> None:
        """Reset provider set (re-evaluates settings)."""
        self.providers = []
        _invalidate_availability_cache()
        self.__post_init__()

    def register(self, provider: WorkflowProvider, *, prepend: bool = False) -> None:
        if provider in self.providers:
            return
        if prepend:
            self.providers.insert(0, provider)
        else:
            self.providers.append(provider)
        self.providers = self._sort_providers(self.providers)
        _invalidate_availability_cache()

    def clear(self) -> None:
        self.providers = []
        _invalidate_availability_cache()

    def iter_providers(self) -> Iterator[WorkflowProvider]:
        yield from self.providers

    def iter_workflow_entries(self) -> Iterator[Tuple[str, Path]]:
        seen: set[str] = set()
        for provider in self.providers:
            for name in provider.iter_workflow_names():
                if name in seen:
                    continue
                directory = provider.get_workflow_directory(name)
                if directory is None:
                    continue
                seen.add(name)
                yield name, directory

    def iter_workflow_names(self) -> Iterator[str]:
        for name, _ in self.iter_workflow_entries():
            yield name

    def iter_workflow_directories(self) -> Iterator[Path]:
        for _, directory in self.iter_workflow_entries():
            yield directory

    def get_workflow_directory(self, workflow_name: str) -> Path:
        for provider in self.providers:
            directory = provider.get_workflow_directory(workflow_name)
            if directory is not None:
                return directory
        raise FileNotFoundError(f"No workflow named '{workflow_name}' found in registered providers.")

    def get_provider_for(self, workflow_name: str) -> WorkflowProvider:
        for provider in self.providers:
            directory = provider.get_workflow_directory(workflow_name)
            if directory is not None:
                return provider
        raise FileNotFoundError(f"No workflow named '{workflow_name}' found in registered providers.")

    def _sort_providers(self, providers: Sequence[WorkflowProvider]) -> List[WorkflowProvider]:
        return sorted(providers, key=lambda provider: getattr(provider, "priority", 0), reverse=True)


registry = WorkflowProviderRegistry()


def _normalize_provider(candidate, label: str) -> Optional[WorkflowProvider]:
    obj = candidate
    if callable(candidate) and not hasattr(candidate, "iter_workflow_names"):
        try:
            obj = candidate()
        except Exception as error:
            log.error("Calling workflow provider factory '%s' failed: %s", label, error)
            return None

    if all(hasattr(obj, attr) for attr in ("iter_workflow_names", "get_workflow_directory", "get_module_path")):
        return obj

    log.error("Workflow provider '%s' did not yield a valid provider.", label)
    return None


def register_workflow_provider(*, name: str | None = None):
    """
    Decorator to register a workflow provider (instance or factory) via venusian scan.
    Used by engine-internal providers and extensions that mark themselves for scanning.
    """

    def decorator(candidate):
        label = name or getattr(candidate, "__name__", str(candidate))
        provider_instance: WorkflowProvider | None = None

        def resolve():
            nonlocal provider_instance
            if provider_instance is None:
                provider_instance = _normalize_provider(candidate, label)
            return provider_instance

        def callback(scanner, _name, _ob):
            provider = resolve()
            if provider is not None:
                registry.register(provider)

        venusian.attach(candidate, callback)
        provider = resolve()
        if provider is not None:
            registry.register(provider)
        return candidate

    return decorator


def get_workflow_directory(workflow_name: str) -> Path:
    return registry.get_workflow_directory(workflow_name)


@functools.lru_cache(maxsize=512)
def workflow_definition_available(workflow_name: str) -> bool:
    """True if any registered provider currently serves this workflow.

    Used to detect orphan WorkflowInstance rows whose definition has been
    removed (e.g. when an extension drops a workflow but instances remain
    in the database). Callers use this to skip reminder/notification work
    and to mark BFF responses as read-only.

    The result is cached and invalidated whenever the provider registry
    mutates (register/clear/reload), so callers may invoke this in tight
    loops without paying for repeated filesystem lookups.
    """
    try:
        registry.get_workflow_directory(workflow_name)
        return True
    except FileNotFoundError:
        return False


def _invalidate_availability_cache() -> None:
    workflow_definition_available.cache_clear()


def get_workflow_module_path(workflow_name: str) -> Optional[str]:
    provider = registry.get_provider_for(workflow_name)
    return provider.get_module_path(workflow_name)


def iter_workflow_entries() -> Iterator[Tuple[str, Path]]:
    return registry.iter_workflow_entries()


def iter_workflow_directories() -> Iterator[Path]:
    return registry.iter_workflow_directories()


def iter_workflow_names() -> Iterator[str]:
    return registry.iter_workflow_names()


def get_provider(workflow_name: str) -> WorkflowProvider:
    return registry.get_provider_for(workflow_name)


__all__ = [
    "FileSystemWorkflowProvider",
    "WorkflowProvider",
    "WorkflowProviderRegistry",
    "get_provider",
    "get_workflow_directory",
    "get_workflow_module_path",
    "iter_workflow_directories",
    "iter_workflow_entries",
    "iter_workflow_names",
    "registry",
    "workflow_definition_available",
]


def get_workflow_functions_env(workflow_name: str) -> dict[str, Any]:
    module_path = get_workflow_module_path(workflow_name)
    if not module_path:
        return {}
    try:
        return env_from_module(module_path)
    except ImportError:
        log.debug("Workflow module '%s' could not be imported for workflow '%s'", module_path, workflow_name)
        return {}


@functools.lru_cache(maxsize=1)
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
        module_path = get_workflow_module_path(name)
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
    workflow_names = tuple(sorted(iter_workflow_names()))
    return list(_model_to_workflows(workflow_names).get(model_name, []))
