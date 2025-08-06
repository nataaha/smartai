from typing import Optional
from pydantic import BaseModel


class TaskRequest(BaseModel):
    job: str
    data_source: Optional[str] = "database"