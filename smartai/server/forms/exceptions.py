from __future__ import annotations


class FormError(Exception):
    """Base class for form engine errors."""


class FormNotFoundError(FormError):
    """No such form, version, instance or file."""


class VersionConflictError(FormError):
    """The form key or version already exists, or the version can no longer change."""


class FormPermissionError(FormError):
    """The caller may not do this."""


class TransitionNotAllowedError(FormError):
    """The workflow has no such transition from the instance's current state."""


class InvalidUploadError(FormError):
    """The uploaded file is not an acceptable image."""


class FormValidationError(FormError):
    """The submitted data does not satisfy the form. `errors` maps field path -> messages."""

    def __init__(self, errors: dict[str, list[str]]) -> None:
        super().__init__("The form data is not valid.")
        self.errors = errors
