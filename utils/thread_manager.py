"""
Thread Management for Scoping Agent
Handles mapping between user-facing scoping_thread_id and LangGraph checkpoint thread IDs.
Also manages cleanup of abandoned threads.
"""

import asyncio
import uuid
from datetime import datetime, timedelta
from typing import Dict, Optional

# In-memory storage for thread metadata
# In production, this should use Redis for persistence across restarts
# Format: {scoping_thread_id: {langgraph_thread_id, user_id, created_at, last_activity}}
_thread_metadata: Dict[str, Dict] = {}

# Timeout for abandoned threads (30 minutes)
THREAD_TIMEOUT_MINUTES = 30


def create_scoping_thread(user_id: int) -> tuple[str, str]:
    """
    Create a new scoping thread with metadata tracking.

    Args:
        user_id: User ID for ownership tracking

    Returns:
        Tuple of (scoping_thread_id, langgraph_thread_id)
    """
    scoping_thread_id = str(uuid.uuid4())
    langgraph_thread_id = str(uuid.uuid4())

    _thread_metadata[scoping_thread_id] = {
        "langgraph_thread_id": langgraph_thread_id,
        "user_id": user_id,
        "created_at": datetime.utcnow(),
        "last_activity": datetime.utcnow()
    }

    return scoping_thread_id, langgraph_thread_id


def get_langgraph_thread_id(scoping_thread_id: str) -> Optional[str]:
    """
    Get LangGraph thread ID from scoping thread ID.

    Args:
        scoping_thread_id: User-facing thread ID

    Returns:
        LangGraph thread ID or None if not found
    """
    metadata = _thread_metadata.get(scoping_thread_id)
    if metadata:
        return metadata["langgraph_thread_id"]
    return None


def verify_thread_ownership(scoping_thread_id: str, user_id: int) -> bool:
    """
    Verify that a thread belongs to a specific user.

    Args:
        scoping_thread_id: User-facing thread ID
        user_id: User ID to verify

    Returns:
        True if thread belongs to user, False otherwise
    """
    metadata = _thread_metadata.get(scoping_thread_id)
    if not metadata:
        return False
    return metadata["user_id"] == user_id


def update_thread_activity(scoping_thread_id: str) -> None:
    """
    Update last activity timestamp for a thread.

    Args:
        scoping_thread_id: User-facing thread ID
    """
    metadata = _thread_metadata.get(scoping_thread_id)
    if metadata:
        metadata["last_activity"] = datetime.utcnow()


def get_thread_metadata(scoping_thread_id: str) -> Optional[Dict]:
    """
    Get full thread metadata.

    Args:
        scoping_thread_id: User-facing thread ID

    Returns:
        Thread metadata dict or None if not found
    """
    return _thread_metadata.get(scoping_thread_id)


def cleanup_thread(scoping_thread_id: str) -> bool:
    """
    Remove thread metadata.

    Args:
        scoping_thread_id: User-facing thread ID

    Returns:
        True if thread was removed, False if not found
    """
    if scoping_thread_id in _thread_metadata:
        del _thread_metadata[scoping_thread_id]
        return True
    return False


def find_abandoned_threads() -> list[str]:
    """
    Find threads that have been inactive for more than THREAD_TIMEOUT_MINUTES.

    Returns:
        List of scoping_thread_ids that are abandoned
    """
    cutoff_time = datetime.utcnow() - timedelta(minutes=THREAD_TIMEOUT_MINUTES)
    abandoned = []

    for thread_id, metadata in _thread_metadata.items():
        if metadata["last_activity"] < cutoff_time:
            abandoned.append(thread_id)

    return abandoned


async def cleanup_abandoned_threads_task():
    """
    Background task that runs every 5 minutes to cleanup abandoned threads.
    This should be started when the app starts.
    """
    while True:
        try:
            abandoned_threads = find_abandoned_threads()
            for thread_id in abandoned_threads:
                print(f"[Thread Cleanup] Removing abandoned thread: {thread_id}")
                cleanup_thread(thread_id)
                # Note: LangGraph MemorySaver will eventually garbage collect the checkpoint
        except Exception as e:
            print(f"[Thread Cleanup] Error during cleanup: {str(e)}")

        # Wait 5 minutes before next cleanup
        await asyncio.sleep(5 * 60)
