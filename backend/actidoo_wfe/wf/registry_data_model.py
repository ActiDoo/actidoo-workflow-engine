# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

"""Register storage models and resolve the models declared by a workflow extension."""

from actidoo_wfe.wf.exceptions import DataModelAccessDeniedError
from actidoo_wfe.wf.service_data_models import DataModelDescriptor, DataModelRegistry, create_registered_data_model_tables, data_model_registry, register_data_model

__all__ = ["DataModelDescriptor", "DataModelRegistry", "create_registered_data_model_tables", "data_model_registry", "get_declared_model", "register_data_model"]


def get_declared_model(model_name: str, allowed_data_models: set[str]) -> type:
    """Return a model class from the workflow's DATA_MODELS declaration."""
    if model_name not in allowed_data_models:
        raise DataModelAccessDeniedError(model_name, allowed_data_models)
    return data_model_registry.get(model_name).model_class
