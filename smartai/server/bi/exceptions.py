from __future__ import annotations


class BiError(Exception):
    """Base class for `/bi` errors."""


class BiNotConfiguredError(BiError):
    """The config has no `superset:` section."""


class DashboardNotFoundError(BiError):
    """No such dashboard (or it belongs to another organisation)."""


class BiPermissionError(BiError):
    """The caller lacks the `dashboards` permission this needs."""


class EmbedOriginError(BiError):
    """The page asking to embed is on an origin `superset.allowed_domains` leaves out
    (Superset would refuse the dashboard's iframe with a bare 403)."""


class SsoCodeError(BiError):
    """A sign-in code that is unknown, expired, already used, or redeemed with the wrong credentials."""


class SupersetUnavailableError(BiError):
    """Superset (or the state store) cannot be reached."""


class SupersetRequestError(BiError):
    """Superset refused a request of the service account."""
