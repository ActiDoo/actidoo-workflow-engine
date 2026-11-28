# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 ActiDoo GmbH

import uuid

from actidoo_wfe.wf.constants import BFF_CONTRACT_VERSION


class WorkflowSpecNotFoundException(Exception):
    pass


class InvalidWorkflowSpecException(Exception):
    pass


class UserMayNotStartWorkflowException(Exception):
    pass


class WorkflowCopySourceNotFoundException(Exception):
    pass


class UserMayNotCopyWorkflowException(Exception):
    pass


class FormNotFoundException(Exception):
    pass


class TaskNotFoundException(Exception):
    pass


class TaskAlreadyAssignedToDifferentUserException(Exception):
    pass


class TaskIsNotInReadyUsertasksException(Exception):
    pass


class OptionsFileNotSpecifiedException(Exception):
    pass


class OptionsFileNotExistsException(Exception):
    pass


class OptionsFileCouldNotBeReadException(Exception):
    pass


class OptionFunctionNotFound(Exception):
    pass


class AttachmentNotFoundException(Exception):
    pass


class TaskCannotBeUnassignedException(Exception):
    pass


class TaskContainsUnexpectedData(Exception):
    def __init__(self, message):
        super().__init__(message)


class ValidationResultContainsErrors(Exception):
    def __init__(self, message, error_schema):
        super().__init__(message)
        self.error_schema = error_schema


class UserMayNotAdministrateThisWorkflowException(Exception):
    pass


class UserMayNotAdministrateUsersException(Exception):
    pass


class TaskIsNotErroneousException(Exception):
    pass


class WorkflowInstanceAlreadyFinishedException(Exception):
    """Raised when a write path is asked to change an instance that is already completed.

    A finished instance is either completed or already cancelled - cancelling it
    again would rewrite a closed history, so the request is refused instead.
    """

    def __init__(self, workflow_instance_id: uuid.UUID):
        self.workflow_instance_id = workflow_instance_id
        super().__init__(f"Workflow instance '{workflow_instance_id}' is already finished")


class WorkflowInstanceBusyException(Exception):
    """Raised when the instance row lock could not be taken in time.

    Another request is still working on the instance - typically a service
    task waiting on an external system. The caller reloads and tries again
    later instead of waiting for the other request to finish.
    """

    def __init__(self, workflow_instance_id: uuid.UUID):
        self.workflow_instance_id = workflow_instance_id
        super().__init__(f"Workflow instance '{workflow_instance_id}' is being processed by another request")


class WorkflowDefinitionMissingError(Exception):
    """Raised when a workflow instance's definition is no longer served by any provider.

    Used by write paths (submit, assign, admin actions) to surface a clear HTTP 410 to
    clients that try to act on an orphan instance. Read paths do not raise — they mark
    the response as read-only and let the frontend disable UI controls.
    """

    def __init__(self, workflow_name: str):
        self.workflow_name = workflow_name
        super().__init__(f"Workflow definition '{workflow_name}' is not available from any provider")


class ClientVersionMismatchError(Exception):
    """Raised when a BFF request does not carry exactly the backend's BFF contract
    version - the client is either a stale tab that survived a deploy or a bundle
    newer than a rolled-back backend. Either way it may speak a different data
    contract, so all BFF access is refused (ADR 011).
    """

    def __init__(self, client_version: int | None):
        self.client_version = client_version
        seen = "none" if client_version is None else str(client_version)
        super().__init__(f"Client BFF contract version {seen} does not match the server's {BFF_CONTRACT_VERSION}")


class TaskNotAccessibleException(Exception):
    """Raised when a user tries to access a task (and its templates) they may not see."""


class FormTemplatesDisabledException(Exception):
    """Raised when form templates are saved/resolved for a form whose template_mode is off."""


class FormTemplatesNotAvailableException(Exception):
    """Raised when a task carries no form, so templates cannot apply."""


class TemplateNotFoundException(Exception):
    """Raised when a form template does not exist or is not owned by the requesting user."""


class DataModelNotFoundError(KeyError):
    """Raised when a data model name is not in the registry."""


class DataModelForbiddenError(Exception):
    """Raised when the user may not see what a data model holds (403)."""


class DataModelAccessDeniedError(Exception):
    """Raised when a workflow accesses a data model it did not declare."""

    def __init__(self, model_name: str, allowed: set[str]):
        self.model_name = model_name
        self.allowed = allowed
        super().__init__(
            f"Access denied to data model '{model_name}'. Allowed models for this workflow: {sorted(allowed)}",
        )


class NumberAllocationFailedError(Exception):
    """Raised when a number range could not issue a number (ADR 012).

    Either every candidate collided within the attempt budget, or a lock wait timed
    out because a concurrent allocation held the scope until its transaction
    committed. Both leave the task erroneous and repeatable through the admin retry,
    which will hand back the number if one was in fact issued.
    """

    def __init__(self, model_name: str, scope_key: str, reason: str):
        self.model_name = model_name
        self.scope_key = scope_key
        self.reason = reason
        scope = f" (scope {scope_key!r})" if scope_key else ""
        super().__init__(f"Could not allocate a number from '{model_name}'{scope}: {reason}.")


class DataSourceNotFoundError(KeyError):
    """The named source does not exist or the user cannot read it."""


class DataSourceParameterError(ValueError):
    """Raised when the parameters given to a data source do not fit its function (422)."""

    def __init__(self, source_name: str, errors: list[dict]):
        super().__init__(f"Data source '{source_name}': invalid parameters")
        self.errors = errors


class DataSourceRecordNotFoundError(Exception):
    """Raised when a data source does not deliver a record to the user, or the record
    does not offer the action asked for (deliberately indistinguishable, 404)."""


class DataSourceResourceError(Exception):
    """Raised when the query of a data source reads something the source does not declare."""


class ProjectionNotFoundError(KeyError):
    """Raised when a projection name is not in the registry."""

    def __init__(self, name: str, available: list[str]):
        super().__init__(f"Projection '{name}' is not registered. Available: {available}")
        self.name = name


class PageNotFoundError(Exception):
    """Raised when a page or one of its sources does not exist for the user.

    Unknown and not allowed are deliberately indistinguishable (404).
    """


class PageDefinitionError(Exception):
    """Raised when a page function uses the page in a way that cannot be rendered."""
