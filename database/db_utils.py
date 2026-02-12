# db_utils.py

"""
Type conversion utilities for PostgreSQL integration.
Handles conversion between Python datetime objects and ISO 8601 strings.
"""

import json
from datetime import datetime
from typing import Any, Dict, Optional


def datetime_to_iso(dt: Optional[datetime]) -> Optional[str]:
    """
    Convert Python datetime to ISO 8601 string.

    Args:
        dt: Python datetime object or None

    Returns:
        ISO 8601 formatted string or None
    """
    if dt is None:
        return None
    return dt.isoformat()


def iso_to_datetime(iso_str: Optional[str]) -> Optional[datetime]:
    """
    Convert ISO 8601 string to Python datetime.

    Args:
        iso_str: ISO 8601 formatted string or None

    Returns:
        Python datetime object or None
    """
    if iso_str is None:
        return None
    return datetime.fromisoformat(iso_str)


def serialize_course_state(course_state: Dict[str, Any]) -> Dict[str, Any]:
    """
    Serialize CourseState for JSONB storage.
    Converts datetime objects to ISO strings and handles Pydantic models.

    Args:
        course_state: Raw CourseState dictionary from LangGraph

    Returns:
        Serialized dictionary safe for JSONB storage
    """
    serialized = {}

    for key, value in course_state.items():
        if value is None:
            serialized[key] = None
        elif isinstance(value, datetime):
            serialized[key] = datetime_to_iso(value)
        elif hasattr(value, 'model_dump'):
            # Pydantic model - convert to dict
            serialized[key] = value.model_dump()
        elif isinstance(value, dict):
            # Recursively serialize nested dicts
            serialized[key] = serialize_course_state(value)
        elif isinstance(value, list):
            # Handle lists of Pydantic models or dicts
            serialized[key] = [
                item.model_dump() if hasattr(item, 'model_dump')
                else serialize_course_state(item) if isinstance(item, dict)
                else item
                for item in value
            ]
        else:
            serialized[key] = value

    return serialized


def deserialize_course_state(jsonb_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Deserialize CourseState from JSONB storage.
    Converts ISO strings back to datetime objects where needed.

    Args:
        jsonb_data: Data retrieved from JSONB column

    Returns:
        Deserialized CourseState dictionary
    """
    deserialized = {}

    # List of keys that should be converted to datetime
    datetime_keys = ['created_at', 'updated_at']

    for key, value in jsonb_data.items():
        if value is None:
            deserialized[key] = None
        elif key in datetime_keys and isinstance(value, str):
            deserialized[key] = iso_to_datetime(value)
        elif isinstance(value, dict):
            # Recursively deserialize nested dicts
            deserialized[key] = deserialize_course_state(value)
        elif isinstance(value, list):
            # Handle lists that might contain dicts
            deserialized[key] = [
                deserialize_course_state(item) if isinstance(item, dict)
                else item
                for item in value
            ]
        else:
            deserialized[key] = value

    return deserialized


def truncate_content(content: str, max_length: int = 50000, warning: bool = True) -> str:
    """
    Truncate content to maximum length if needed.

    Args:
        content: Content string to truncate
        max_length: Maximum allowed length (default: 50000)
        warning: Print warning if truncation occurs (default: True)

    Returns:
        Truncated content string
    """
    if len(content) <= max_length:
        return content

    return content[:max_length]


def validate_jsonb_serializable(data: Any) -> bool:
    """
    Validate that data can be serialized to JSON (required for JSONB).

    Args:
        data: Data to validate

    Returns:
        True if serializable, False otherwise
    """
    try:
        json.dumps(data)
        return True
    except (TypeError, ValueError):
        return False
