"""Permissions of the `/connections` API (Casdoor permissions or roles)."""

PERMISSION_VIEW = "workflow:view"
PERMISSION_CREATE = "workflow:create"
PERMISSION_UPDATE = "workflow:update"
PERMISSION_DELETE = "workflow:delete"
#: Start, stop and run now.
PERMISSION_RUN = "workflow:run"
#: Grants every `workflow:` permission.
PERMISSION_ALL = "workflow:*"

#: Casdoor roles granting every `workflow:` permission (compared case-insensitively).
WORKFLOW_ADMIN_ROLES = frozenset({"workflow-admin", "workflow_admin"})

#: Runs listed per page of a connection's history.
RUN_HISTORY_LIMIT = 50
