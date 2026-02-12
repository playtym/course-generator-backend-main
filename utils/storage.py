"""Storage utilities for course state management."""


async def get_course_state(course_id: str, user_id: int) -> dict:
    """
    Get course state from PostgreSQL database.

    This retrieves the saved course state after LangGraph workflow completes.
    Use this for all post-scoping operations (status checks, content retrieval, etc.)

    Args:
        course_id: Our course identifier
        user_id: User ID for ownership verification

    Returns:
        Course state dict from database, or None if not found
    """
    from database.pg_storage import get_final_course_state

    try:
        # Retrieve from PostgreSQL using course_id - properly async
        state = await get_final_course_state(course_id, user_id)
        return state
    except Exception:
        return None
