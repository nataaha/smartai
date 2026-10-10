from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class TaskStatus(BaseModel):
    task_id: str
    run_id: Optional[str] = None
    status: Optional[str] = None
    started_at: Optional[datetime] = None
    closed_at: Optional[datetime] = None
