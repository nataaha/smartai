from typing import List, Dict, Any, Tuple
def get_cors_config(origins: str = ""):
    return origins.split(",")


def from_pairs(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    """Converts a list of key-value tuples into a dictionary."""
    return {k: v for k, v in pairs}

def remove_empty_keys(data: Dict[str, Any]) -> Dict[str, Any]:
    """Removes keys with None or empty values from a dictionary."""
    empty_values = (None, "", [], {})
    return {k: v for k, v in data.items() if v not in empty_values}