from smartai.server.tasks.service import TaskService


def get_task_service() -> TaskService:
    return TaskService()
