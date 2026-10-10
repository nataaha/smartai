from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from smartai.auth.utils import get_current_user
from smartai.server.tasks.dependencies import get_task_service
from smartai.server.tasks.exceptions import OrchestratorUnavailableError, TaskNotFoundError
from smartai.server.tasks.schemas import TaskStatus
from smartai.server.tasks.service import TaskService

router = APIRouter(
    prefix="/tasks",
    tags=["tasks"],
    dependencies=[Depends(get_current_user)],
)

TaskServiceDep = Annotated[TaskService, Depends(get_task_service)]


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, TaskNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    return HTTPException(status_code=503, detail=str(exc))


@router.get("/{task_id}", response_model=TaskStatus)
async def get_task_status(task_id: str, service: TaskServiceDep):
    """Status of a connection run or backfill (or any workflow), by workflow id."""
    try:
        return await service.get_status(task_id)
    except (TaskNotFoundError, OrchestratorUnavailableError) as exc:
        raise _http_error(exc)
