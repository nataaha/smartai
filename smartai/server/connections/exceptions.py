from __future__ import annotations


class ConnectionsError(Exception):
    """Base class for `/connections` errors."""


class ConnectionNotFoundError(ConnectionsError):
    """No such connection (or it belongs to another organisation)."""


class ConnectionPermissionError(ConnectionsError):
    """The caller lacks the `workflow:` permission this needs."""


class ConnectionConflictError(ConnectionsError):
    """The change clashes with another connection or a reserved table."""


class ConnectionInvalidError(ConnectionsError):
    """The connection is not usable as given."""


class OrchestratorUnavailableError(ConnectionsError):
    """Temporal cannot be reached."""


class LookupUnavailableError(ConnectionsError):
    """A lookup's source (the API, ClickHouse or Typesense) did not answer."""


class WarehouseUnavailableError(ConnectionsError):
    """ClickHouse cannot be reached."""
