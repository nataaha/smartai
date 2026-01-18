from datetime import datetime, timezone
from beanie import PydanticObjectId
import re
import logging

# Set up logging
logging.basicConfig(
    filename='logs.txt',
    level=logging.INFO,
    format='%(asctime)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

def log_message(message: str):
    logging.info(message)

def tuples_to_dicts(data, columns):
    """
    Convert an array of tuples to an array of dictionaries using specified column names.
    
    Args:
        data_tuples: List of tuples (your raw ClickHouse query results)
        columns: List of column names corresponding to tuple positions
        
    Returns:
        List of dictionaries with column names as keys
    """
    return [dict(zip(columns, row)) for row in data]

def parse_response(response_text: str):
    """Removes all text between <think> and </think>, including the tags. Deepseek has these tags"""
    return re.sub(r"<think>.*?</think>", "", response_text, flags=re.DOTALL).strip()
    # json_match = re.search(r'({[\s\S]*})', response_text)
    # print(json_match)
    # print("MMMMMMM" * 30)
    # if json_match:
    #     try:
    #         return json.loads(json_match.group(1))
    #     except:
    #         pass
    #
    # return {
    #     "title": "Blog post about",
    #     "body": response_text
    # }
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