from typing import Any, Dict, Optional
from pydantic import BaseModel


class TaskRequest(BaseModel):
    job: str
    data_source: Optional[str] = "database"

class DataStream(BaseModel):
    data: Optional[Dict[str,Any]] = None
