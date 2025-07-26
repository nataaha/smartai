from datetime import datetime, timezone
from beanie import PydanticObjectId

def is_pydantic_object_id(id_value):
    return isinstance(id_value, PydanticObjectId)

def get_duration_from_iso(iso_timestamp: str) -> int:
    """Calculate duration between ISO timestamp and current time."""
    now = datetime.now(timezone.utc)
    timestamp = datetime.fromisoformat(iso_timestamp)
    
    # If the parsed timestamp is naive, make it aware using UTC
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    
    duration = now - timestamp
    return int(duration.total_seconds())