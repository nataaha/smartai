class TaskError(Exception):
    """Base class for task errors."""


class TaskNotFoundError(TaskError):
    """No workflow with that id exists."""


class OrchestratorUnavailableError(TaskError):
    """Temporal could not be reached or answered with an error."""
