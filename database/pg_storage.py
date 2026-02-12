# pg_storage.py

"""
PostgreSQL async storage layer for course content.
Provides semaphore-protected database operations to prevent connection pool exhaustion.
"""

import asyncio
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import Integer, delete, select
from sqlalchemy.orm import selectinload

from models.content_models import BlockContent

from .database import AsyncSessionLocal
from .db_models import CodingExercise as ExerciseDB
from .db_models import CourseSession, LearningBlock
from .db_models import IngestionArtifact as IngestionArtifactDB
from .db_models import IngestionDocument as IngestionDocumentDB
from .db_models import IngestionSection as IngestionSectionDB
from .db_models import IngestionSession as IngestionSessionDB
from .db_models import IngestionSummary as IngestionSummaryDB
from .db_models import QuizQuestion as QuizDB
from .db_models import SubBlockContent as SubBlockDB
from .db_utils import deserialize_course_state, serialize_course_state, truncate_content

# Semaphore to limit concurrent database operations (well below pool limit of 30)
MAX_CONCURRENT_DB_OPS = 15
_db_semaphore = asyncio.Semaphore(MAX_CONCURRENT_DB_OPS)


# ============================================================================
# COURSE SESSION OPERATIONS (Final LangGraph CourseState)
# ============================================================================

async def save_final_course_state(course_id: str, user_id: int, course_state: Dict[str, Any]) -> bool:
    """
    Save the final CourseState when LangGraph workflow completes.

    NOTE: is_technical is NOT updated here - it's immutable after scoping phase.
    It was already set in save_scoping_data and should never change.

    Args:
        course_id: Unique course identifier
        user_id: User ID (for ownership)
        course_state: Complete CourseState dictionary from LangGraph

    Returns:
        True if saved successfully, False otherwise
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Extract denormalized fields for fast querying
                outline = course_state.get("course_outline", {})
                if hasattr(outline, 'model_dump'):
                    outline = outline.model_dump()

                # Basic fields
                topic = course_state.get("original_request", "Untitled")
                # Extract course title from outline
                course_title = outline.get("title", topic) if isinstance(outline, dict) else topic

                # Insert/Update logic...
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                )
                existing = result.scalar_one_or_none()

                if existing:
                    existing.final_state = course_state
                    existing.topic = topic
                    existing.course_title = course_title  # Update course title from outline
                    existing.updated_at = datetime.utcnow()
                    existing.current_stage = "completed"
                else:
                    new_session = CourseSession(
                        course_id=course_id,
                        user_id=user_id,
                        final_state=course_state,
                        topic=topic,
                        course_title=course_title,  # Use extracted title from outline
                        current_stage="completed",
                        is_technical=False, # Default, scoping should have set this
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow()
                    )
                    db.add(new_session)

                await db.commit()
                return True
            except Exception as e:
                print(f"[ERROR DB] Failed to save final course state: {e}")
                await db.rollback()
                return False


async def create_course_draft(
    user_id: int,
    user_request: str,
    time_constraint_minutes: Optional[int] = None
) -> Dict[str, Any]:
    """
    Create a draft course session so ingestion can run before scoping.
    """
    import uuid

    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                course_id = str(uuid.uuid4())
                topic = (user_request.strip() if user_request else "Untitled")[:500]

                session = CourseSession(
                    course_id=course_id,
                    user_id=user_id,
                    final_state={},
                    topic=topic,
                    course_title="Untitled",
                    current_stage="ingestion",
                    is_technical=False,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.add(session)
                await db.commit()
                await db.refresh(session)

                return {
                    "course_id": course_id,
                    "topic": session.topic,
                    "created_at": session.created_at
                }
            except Exception as e:
                await db.rollback()
                raise e




async def get_final_course_state(course_id: str, user_id: Optional[int] = None, skip_ownership_check: bool = False) -> Optional[Dict[str, Any]]:
    """
    Retrieve the final CourseState for a completed workflow.

    NOTE: is_technical is injected from the database column, not from JSONB.

    Args:
        course_id: Unique course identifier
        user_id: User ID (for ownership verification), can be None if skip_ownership_check=True
        skip_ownership_check: If True, skips ownership verification (for shared course access)

    Returns:
        Deserialized CourseState dictionary with is_technical from column, or None if not found
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Build query based on ownership check
                if skip_ownership_check:
                    result = await db.execute(
                        select(CourseSession).where(CourseSession.course_id == course_id)
                    )
                else:
                    # CRITICAL: Filter by user_id to prevent unauthorized access
                    if user_id is None:
                        raise ValueError("user_id required when skip_ownership_check=False")
                    result = await db.execute(
                        select(CourseSession).where(
                            CourseSession.course_id == course_id,
                            CourseSession.user_id == user_id
                        )
                    )
                session = result.scalar_one_or_none()

                if session:
                    state = deserialize_course_state(session.final_state)
                    # Inject is_technical from column (single source of truth)
                    state['_is_technical'] = session.is_technical
                    # Inject banner_image_url from column
                    state['_banner_image_url'] = session.banner_image_url
                    return state
                return None

            except Exception:
                return None


async def update_course_outline_in_session(
    course_id: str,
    user_id: int,
    updated_outline: Dict[str, Any]
) -> bool:
    """
    Update only the course_outline field in CourseSession's final_state JSONB.
    Preserves all other fields in the state (extracted_entities, user_responses, etc.).

    Args:
        course_id: Unique course identifier
        user_id: User ID (for ownership verification)
        updated_outline: Updated course outline dictionary (validated)

    Returns:
        True if updated successfully, False otherwise
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Get current session (with ownership check)
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                )
                session = result.scalar_one_or_none()

                if not session:
                    return False

                # Deserialize current state
                current_state = deserialize_course_state(session.final_state)

                # Update only the course_outline key
                current_state["course_outline"] = updated_outline

                # Also update the denormalized course_title for fast querying
                course_title = updated_outline.get("title", "Untitled")

                # Serialize back to JSONB
                updated_state_json = serialize_course_state(current_state)

                # Update the session
                session.final_state = updated_state_json
                session.course_title = course_title
                session.updated_at = datetime.utcnow()

                await db.commit()
                return True

            except Exception:
                await db.rollback()
                return False


async def save_scoping_data(
    course_id: str,
    user_id: int,
    scoping_data: Dict[str, Any],
    time_constraint_minutes: Optional[int] = None
) -> bool:
    """
    Save scoping data after scope approval.
    This includes full negotiation history and approved scope.

    Args:
        course_id: Unique course identifier
        user_id: User ID (for ownership)
        scoping_data: Full scoping context including negotiation history (JSONB)
        time_constraint_minutes: Extracted time constraint for typed access

    Returns:
        True if saved successfully, False otherwise
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Check if session already exists
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                )
                existing_session = result.scalar_one_or_none()

                if existing_session:
                    # Update existing session
                    existing_session.scoping_data = scoping_data
                    existing_session.time_constraint_minutes = time_constraint_minutes
                    existing_session.updated_at = datetime.utcnow()
                else:
                    # Create new session with scoping data
                    # Extract topic and is_technical from final_approved_scope
                    final_scope = scoping_data.get("final_approved_scope", {})
                    topic = final_scope.get("topic", "Unknown")
                    is_technical = final_scope.get("is_technical", False)

                    session = CourseSession(
                        course_id=course_id,
                        user_id=user_id,
                        scoping_data=scoping_data,
                        time_constraint_minutes=time_constraint_minutes,
                        final_state={},  # Will be filled after course planning
                        topic=topic,
                        course_title="Untitled",  # Will be filled after course planning
                        current_stage="scoping_approved",
                        is_technical=is_technical,
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow()
                    )
                    db.add(session)

                await db.commit()
                return True

            except Exception as e:
                await db.rollback()
                print(f"[ERROR] Failed to save scoping data: {str(e)}")
                return False


async def get_scoping_data(course_id: str, user_id: int) -> Optional[Dict[str, Any]]:
    """
    Retrieve scoping data for a course.

    Args:
        course_id: Unique course identifier
        user_id: User ID (for ownership verification)

    Returns:
        Dict with 'scoping_data' and 'time_constraint_minutes' or None if not found
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                )
                session = result.scalar_one_or_none()

                if session:
                    return {
                        "scoping_data": session.scoping_data,
                        "time_constraint_minutes": session.time_constraint_minutes
                    }
                return None

            except Exception as e:
                print(f"[ERROR] Failed to get scoping data: {str(e)}")
                return None


# ============================================================================
# CONTENT GENERATION OPERATIONS
# ============================================================================

async def initialize_course_content(course_id: str, user_id: int, outline_data: Dict) -> bool:
    """
    Initialize learning blocks for a course based on the outline.

    Args:
        course_id: Unique course identifier
        user_id: User ID (for ownership)
        outline_data: Course outline with learning blocks

    Returns:
        True if initialized successfully
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Get or create course session (MUST filter by user_id)
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                )
                course = result.scalar_one_or_none()

                if not course:
                    # Create minimal course session if it doesn't exist
                    course = CourseSession(
                        course_id=course_id,
                        user_id=user_id,  # CRITICAL: set user_id
                        final_state={},
                        topic=outline_data.get("title", "Unknown"),
                        course_title=outline_data.get("title", "Untitled"),
                        current_stage="content_generation",
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow()
                    )
                    db.add(course)
                    await db.flush()

                # Create learning blocks
                learning_blocks = outline_data.get("learning_blocks", [])
                for block_data in learning_blocks:
                    block_number = block_data.get("block_number")
                    title = block_data.get("title", f"Block {block_number}")
                    preview = block_data.get("preview", "")

                    # Check if block already exists
                    result = await db.execute(
                        select(LearningBlock).where(
                            LearningBlock.course_id == course_id,
                            LearningBlock.block_number == block_number
                        )
                    )
                    existing_block = result.scalar_one_or_none()

                    if not existing_block:
                        learning_block = LearningBlock(
                            course_id=course_id,
                            block_number=block_number,
                            title=title,
                            preview=preview,
                            status="pending",
                            course_session_id=course.id,
                            created_at=datetime.utcnow(),
                            updated_at=datetime.utcnow()
                        )
                        db.add(learning_block)

                await db.commit()
                return True

            except Exception:
                await db.rollback()
                return False


async def update_block_status(
    course_id: str,
    block_number: int,
    status: str,
    error_message: Optional[str] = None
) -> bool:
    """
    Update the status of a learning block.

    Args:
        course_id: Unique course identifier
        block_number: Block number to update
        status: New status (pending, generating, completed, error)
        error_message: Optional error message if status is 'error'

    Returns:
        True if updated successfully
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(LearningBlock).where(
                        LearningBlock.course_id == course_id,
                        LearningBlock.block_number == block_number
                    )
                )
                block = result.scalar_one_or_none()

                if block:
                    block.status = status
                    if error_message:
                        block.error_message = error_message
                    block.updated_at = datetime.utcnow()
                    await db.commit()
                    return True
                else:
                    return False

            except Exception:
                await db.rollback()
                return False


async def complete_block_content(course_id: str, block_content: BlockContent) -> bool:
    """
    Finalize the learning block after generation is complete.
    
    This function:
    1. Verifies that all expected sub-blocks are present (they should have been progressively saved).
    2. Generates/Updates the quiz.
    3. Marks the block as 'completed'.
    
    It intentionally does NOT delete/re-insert sub-blocks to preserve their IDs and timestamps.

    Args:
        course_id: Unique course identifier
        block_content: BlockContent with sub-blocks and quiz

    Returns:
        True if completed successfully
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Get the learning block
                result = await db.execute(
                    select(LearningBlock).where(
                        LearningBlock.course_id == course_id,
                        LearningBlock.block_number == block_content.block_number
                    ).options(selectinload(LearningBlock.sub_blocks), selectinload(LearningBlock.quizzes))
                )
                block = result.scalar_one_or_none()

                if not block:
                    return False

                # Verify sub-block count matches
                # We expect them to be already saved via save_sub_block_progressive
                existing_sub_blocks = block.sub_blocks
                expected_count = len(block_content.sub_blocks)
                actual_count = len(existing_sub_blocks)
                
                if actual_count < expected_count:
                    # Fallback: If for some reason progressive save failed, we might need to insert missing ones.
                    # For now, just log/print a warning. The original logic was destructive, this is safer.
                    print(f"WARNING: Block {block.block_number} has {actual_count} sub-blocks, expected {expected_count}. Some might be missing.")
                    
                    # Optional: We COULD insert missing ones here, but strictly relying on progressive save is cleaner.
                    # Let's trust progressive save for now.

                # Update block status
                block.status = "completed"
                block.updated_at = datetime.utcnow()

                # Delete existing quizzes (safely replace quiz)
                await db.execute(
                    delete(QuizDB).where(QuizDB.learning_block_id == block.id)
                )

                # Add new quiz questions
                if block_content.quiz and block_content.quiz.questions:
                    for idx, question in enumerate(block_content.quiz.questions, start=1):
                        # Map Pydantic QuizQuestion fields to database fields
                        # Pydantic model uses: question, correct_answer_index
                        # Database uses: question_text, correct_answer (letter A-D)
                        correct_answer_letter = chr(ord('A') + question.correct_answer_index)

                        quiz_record = QuizDB(
                            learning_block_id=block.id,
                            question_number=idx,  # Generate from index
                            question_text=question.question,  # Map from 'question'
                            options=question.options,  # Stored as JSONB
                            correct_answer=correct_answer_letter,  # Convert index to letter
                            explanation=question.explanation,
                            created_at=datetime.utcnow(),
                            updated_at=datetime.utcnow()
                        )
                        db.add(quiz_record)

                await db.commit()
                return True

            except Exception as e:
                await db.rollback()
                print(f"Error completing block: {e}")
                return False


async def save_sub_block_progressive(course_id: str, block_number: int, sub_block_number: int, title: str, content: str) -> bool:
    """
    Save a single sub-block as soon as it's generated (for progressive content display).

    Args:
        course_id: Unique course identifier
        block_number: Block number
        sub_block_number: Sub-block number (1-based)
        title: Sub-block title
        content: Sub-block markdown content

    Returns:
        True if saved successfully
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Get the learning block
                result = await db.execute(
                    select(LearningBlock).where(
                        LearningBlock.course_id == course_id,
                        LearningBlock.block_number == block_number
                    )
                )
                block = result.scalar_one_or_none()

                if not block:
                    return False

                # Check if sub-block already exists
                existing_result = await db.execute(
                    select(SubBlockDB).where(
                        SubBlockDB.learning_block_id == block.id,
                        SubBlockDB.sub_block_number == sub_block_number
                    )
                )
                existing_sub_block = existing_result.scalar_one_or_none()

                content_text = truncate_content(content, max_length=50000)

                if existing_sub_block:
                    # Update existing sub-block
                    existing_sub_block.title = title
                    existing_sub_block.content = content_text
                    existing_sub_block.status = "completed"
                    existing_sub_block.updated_at = datetime.utcnow()
                else:
                    # Insert new sub-block with completed status
                    sub_block_record = SubBlockDB(
                        learning_block_id=block.id,
                        sub_block_number=sub_block_number,
                        title=title,
                        content=content_text,
                        status="completed",
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow()
                    )
                    db.add(sub_block_record)

                # Update block timestamp
                block.updated_at = datetime.utcnow()

                await db.commit()
                return True

            except Exception:
                await db.rollback()
                return False


# ============================================================================
# CODING EXERCISE OPERATIONS
# ============================================================================

async def save_coding_exercise(course_id: str, block_number: int, exercise_data: Dict[str, Any]) -> bool:
    """
    Save a generated coding exercise for a learning block.

    Args:
        course_id: Unique course identifier
        block_number: Block number for the exercise
        exercise_data: Dictionary containing problem_description and starter_code

    Returns:
        True if saved successfully
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Get the learning block
                result = await db.execute(
                    select(LearningBlock).where(
                        LearningBlock.course_id == course_id,
                        LearningBlock.block_number == block_number
                    )
                )
                block = result.scalar_one_or_none()

                if not block:
                    return False

                # Check if exercise already exists (delete old one if regenerating)
                await db.execute(
                    delete(ExerciseDB).where(ExerciseDB.learning_block_id == block.id)
                )

                # Create new exercise
                exercise_record = ExerciseDB(
                    learning_block_id=block.id,
                    problem_description=exercise_data.get("problem_description", ""),
                    starter_code=exercise_data.get("starter_code"),
                    language=exercise_data.get("language", "python"),
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.add(exercise_record)

                await db.commit()
                return True

            except Exception:
                await db.rollback()
                return False


async def get_coding_exercise(course_id: str, block_number: int, user_id: int) -> Optional[Dict[str, Any]]:
    """
    Retrieve coding exercise for a specific block.

    Args:
        course_id: Unique course identifier
        block_number: Block number
        user_id: User ID (for ownership verification)

    Returns:
        Dictionary with exercise data or None if not found
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Verify ownership
                if not await verify_course_ownership(course_id, user_id):
                    return None

                # Get the learning block with exercise
                result = await db.execute(
                    select(LearningBlock).where(
                        LearningBlock.course_id == course_id,
                        LearningBlock.block_number == block_number
                    ).options(selectinload(LearningBlock.exercises))
                )
                block = result.scalar_one_or_none()

                if not block:
                    return None

                if not block.exercises:
                    return None

                # Return the first (and should be only) exercise
                exercise = block.exercises[0]
                return {
                    "block_number": block_number,
                    "problem_description": exercise.problem_description,
                    "starter_code": exercise.starter_code,
                    "language": exercise.language,
                    "created_at": exercise.created_at.isoformat() if exercise.created_at else None
                }

            except Exception:
                return None


async def get_course_content(course_id: str, user_id: int) -> Optional[Dict[str, Any]]:
    """
    Retrieve all content for a course.

    Args:
        course_id: Unique course identifier
        user_id: User ID (for ownership verification)

    Returns:
        Dictionary with blocks, their content, and metadata
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Get course session with all learning blocks (MUST filter by user_id)
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                    .options(selectinload(CourseSession.learning_blocks))
                )
                course = result.scalar_one_or_none()

                if not course:
                    return None

                # Build course content structure
                blocks_data = []
                for block in course.learning_blocks:
                    # Get sub-blocks
                    sub_blocks_result = await db.execute(
                        select(SubBlockDB).where(SubBlockDB.learning_block_id == block.id)
                        .order_by(SubBlockDB.sub_block_number)
                    )
                    sub_blocks = sub_blocks_result.scalars().all()

                    # Get quiz questions
                    quiz_result = await db.execute(
                        select(QuizDB).where(QuizDB.learning_block_id == block.id)
                        .order_by(QuizDB.question_number)
                    )
                    quiz_questions = quiz_result.scalars().all()

                    block_data = {
                        "block_number": block.block_number,
                        "title": block.title,
                        "status": block.status,
                        "error_message": block.error_message,
                        "sub_blocks": [
                            {
                                "sub_block_number": sb.sub_block_number,
                                "title": sb.title,
                                "content": sb.content
                            }
                            for sb in sub_blocks
                        ],
                        "quiz": {
                            "questions": [
                                {
                                    "question_number": q.question_number,
                                    "question_text": q.question_text,
                                    "options": q.options,
                                    "correct_answer": q.correct_answer,
                                    "explanation": q.explanation
                                }
                                for q in quiz_questions
                            ]
                        } if quiz_questions else None
                    }
                    blocks_data.append(block_data)

                return {
                    "course_id": course_id,
                    "topic": course.topic,
                    "course_title": course.course_title,
                    "blocks": blocks_data
                }

            except Exception:
                return None


async def get_block_content(course_id: str, block_number: int, user_id: int) -> Optional[Dict[str, Any]]:
    """
    Retrieve content for a specific block.

    Args:
        course_id: Unique course identifier
        block_number: Block number to retrieve
        user_id: User ID (for ownership verification)

    Returns:
        Dictionary with block content or None if not found
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Join with CourseSession to verify ownership
                result = await db.execute(
                    select(LearningBlock)
                    .join(CourseSession)
                    .where(
                        LearningBlock.course_id == course_id,
                        LearningBlock.block_number == block_number,
                        CourseSession.user_id == user_id  # CRITICAL: verify ownership
                    ).options(selectinload(LearningBlock.sub_blocks), selectinload(LearningBlock.quizzes))
                )
                block = result.scalar_one_or_none()

                if not block:
                    return None

                return {
                    "block_number": block.block_number,
                    "title": block.title,
                    "status": block.status,
                    "error_message": block.error_message,
                    "sub_blocks": [
                        {
                            "sub_block_number": sb.sub_block_number,
                            "title": sb.title,
                            "content": sb.content,
                            "status": sb.status  # Include status for progressive loading
                        }
                        for sb in block.sub_blocks
                    ],
                    "quiz": {
                        "questions": [
                            {
                                "question_number": q.question_number,
                                "question_text": q.question_text,
                                "options": q.options,
                                "correct_answer": q.correct_answer,
                                "explanation": q.explanation
                            }
                            for q in block.quizzes
                        ]
                    } if block.quizzes else None
                }

            except Exception:
                return None


# ============================================================================
# UTILITY OPERATIONS
# ============================================================================

async def get_storage_stats() -> Dict[str, int]:
    """
    Get database statistics for monitoring.

    Returns:
        Dictionary with counts of sessions, blocks, sub-blocks, and quizzes
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Count sessions
                sessions_result = await db.execute(select(CourseSession))
                sessions_count = len(sessions_result.scalars().all())

                # Count learning blocks
                blocks_result = await db.execute(select(LearningBlock))
                blocks_count = len(blocks_result.scalars().all())

                # Count sub-blocks
                sub_blocks_result = await db.execute(select(SubBlockDB))
                sub_blocks_count = len(sub_blocks_result.scalars().all())

                # Count quiz questions
                quizzes_result = await db.execute(select(QuizDB))
                quizzes_count = len(quizzes_result.scalars().all())

                return {
                    "course_sessions": sessions_count,
                    "learning_blocks": blocks_count,
                    "sub_blocks": sub_blocks_count,
                    "quiz_questions": quizzes_count
                }

            except Exception:
                return {
                    "course_sessions": 0,
                    "learning_blocks": 0,
                    "sub_blocks": 0,
                    "quiz_questions": 0
                }


async def mark_course_content_complete(course_id: str, user_id: int) -> bool:
    """
    Mark course content generation as completed.
    Updates content_generation_completed_at timestamp.

    Args:
        course_id: Course identifier
        user_id: User ID (for ownership verification)

    Returns:
        True if successful, False otherwise
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # CRITICAL: Filter by user_id
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                )
                session = result.scalar_one_or_none()

                if session:
                    session.content_generation_completed_at = datetime.utcnow()
                    session.updated_at = datetime.utcnow()
                    await db.commit()
                    return True
                else:
                    return False

            except Exception:
                await db.rollback()
                return False


async def delete_course(course_id: str, user_id: int) -> bool:
    """
    Delete a course and all associated content.

    Args:
        course_id: Unique course identifier
        user_id: User ID (for ownership verification)

    Returns:
        True if deleted successfully
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # CRITICAL: Filter by user_id to prevent deleting other users' courses
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                )
                course = result.scalar_one_or_none()

                if course:
                    await db.delete(course)  # Cascade will delete all related content
                    await db.commit()
                    return True
                else:
                    return False

            except Exception:
                await db.rollback()
                return False


# ============================================================================
# DASHBOARD & USER QUERIES
# ============================================================================

async def get_user_courses(user_id: int) -> List[Dict[str, Any]]:
    """
    Get all courses for a user (for dashboard).

    Args:
        user_id: User ID

    Returns:
        List of course summaries with metadata
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Get all courses for user with learning blocks
                result = await db.execute(
                    select(CourseSession)
                    .where(CourseSession.user_id == user_id)
                    .options(selectinload(CourseSession.learning_blocks))
                    .order_by(CourseSession.created_at.desc())
                )
                courses = result.scalars().all()

                course_summaries = []
                for course in courses:
                    # Count completed blocks
                    blocks_completed = sum(1 for block in course.learning_blocks if block.status == "completed")
                    blocks_total = len(course.learning_blocks)

                    course_summaries.append({
                        "course_id": course.course_id,
                        "title": course.course_title or "Untitled",
                        "topic": course.topic,
                        "created_at": course.created_at,
                        "updated_at": course.updated_at,
                        "current_stage": course.current_stage,
                        "blocks_completed": blocks_completed,
                        "blocks_total": blocks_total,
                        "content_generation_completed": course.content_generation_completed_at is not None,
                        "is_public": course.is_public
                    })

                return course_summaries

            except Exception:
                return []


async def verify_course_ownership(course_id: str, user_id: int) -> bool:
    """
    Verify that a user owns a specific course.

    Args:
        course_id: Course identifier
        user_id: User ID

    Returns:
        True if user owns the course, False otherwise
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                )
                course = result.scalar_one_or_none()
                return course is not None

            except Exception:
                return False


async def is_course_public(course_id: str) -> bool:
    """
    Check if a course is marked as public.

    Args:
        course_id: Course identifier

    Returns:
        True if course is public, False otherwise (or if course doesn't exist)
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(CourseSession.is_public).where(
                        CourseSession.course_id == course_id
                    )
                )
                is_public = result.scalar_one_or_none()
                return is_public if is_public is not None else False

            except Exception:
                return False


async def get_course_owner_id(course_id: str) -> Optional[int]:
    """
    Get the owner's user_id for a course.

    Args:
        course_id: Course identifier

    Returns:
        User ID of course owner, or None if course doesn't exist
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(CourseSession.user_id).where(
                        CourseSession.course_id == course_id
                    )
                )
                user_id = result.scalar_one_or_none()
                return user_id

            except Exception:
                return None


async def get_course_by_id(course_id: str):
    """
    Get course metadata by ID (for coach feature and access control).

    Args:
        course_id: Course identifier

    Returns:
        Object with user_id, topic, is_public attributes, or None if not found
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id
                    )
                )
                course = result.scalar_one_or_none()
                return course

            except Exception:
                return None


async def log_course_view(course_id: str, viewer_user_id: int, ip_address: str = None) -> bool:
    """
    Log a course view for audit trail.
    Only logs non-owner views (owner views are not tracked).

    Args:
        course_id: Course identifier
        viewer_user_id: User ID of the viewer
        ip_address: Optional IP address of viewer

    Returns:
        True if logged successfully, False otherwise
    """
    from database.db_models import CourseView

    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                view = CourseView(
                    course_id=course_id,
                    viewer_user_id=viewer_user_id,
                    ip_address=ip_address
                )
                db.add(view)
                await db.commit()
                return True

            except Exception:
                await db.rollback()
                return False


async def toggle_course_privacy(course_id: str, user_id: int, is_public: bool) -> bool:
    """
    Toggle course privacy setting (owner only).

    Args:
        course_id: Course identifier
        user_id: User ID (must be owner)
        is_public: New privacy setting

    Returns:
        True if updated successfully, False otherwise
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Verify ownership first
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                )
                course = result.scalar_one_or_none()

                if not course:
                    return False

                # Update privacy setting
                course.is_public = is_public
                await db.commit()
                return True

            except Exception:
                await db.rollback()
                return False


async def save_banner_url(course_id: str, user_id: int, banner_url: str) -> bool:
    """
    Save banner image URL for a course.

    Args:
        course_id: Course identifier
        user_id: User ID (must be owner)
        banner_url: Cloudinary URL for the banner image

    Returns:
        True if saved successfully, False otherwise
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Verify ownership and get course
                result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                )
                course = result.scalar_one_or_none()

                if not course:
                    return False

                # Update banner URL
                course.banner_image_url = banner_url
                await db.commit()
                return True

            except Exception as e:
                await db.rollback()
                print(f"[ERROR] Failed to save banner URL: {e}")
                return False


# ============================================================================
# CONTENT EDITING OPERATIONS
# ============================================================================

async def update_sub_block_content(
    course_id: str,
    block_number: int,
    sub_block_index: int,
    updated_content: str,
    user_id: int
) -> bool:
    """
    Update content for a specific sub-block.

    Args:
        course_id: Course identifier
        block_number: Block number (1-based)
        sub_block_index: Sub-block index (0-based)
        updated_content: New markdown content
        user_id: User ID (for ownership verification)

    Returns:
        True if updated successfully, False otherwise
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # First, get the learning block
                block_result = await db.execute(
                    select(LearningBlock).where(
                        LearningBlock.course_id == course_id,
                        LearningBlock.block_number == block_number
                    )
                )
                learning_block = block_result.scalar_one_or_none()

                if not learning_block:
                    return False

                # Then get the sub-block
                result = await db.execute(
                    select(SubBlockDB).where(
                        SubBlockDB.learning_block_id == learning_block.id,
                        SubBlockDB.sub_block_number == sub_block_index + 1  # DB uses 1-based
                    )
                )
                sub_block = result.scalar_one_or_none()

                if not sub_block:
                    return False

                # Verify ownership through course
                course_result = await db.execute(
                    select(CourseSession).where(
                        CourseSession.course_id == course_id,
                        CourseSession.user_id == user_id
                    )
                )
                course = course_result.scalar_one_or_none()
                if not course:
                    return False  # Not owner

                # Update content
                sub_block.content = updated_content
                await db.commit()
                return True

            except Exception as e:
                print(f"[ERROR] Failed to update sub-block content: {e}")
                await db.rollback()
                return False


# ============================================================================
# ATTACHMENT OPERATIONS
# ============================================================================

async def save_attachment(
    course_id: str,
    block_number: int,
    sub_block_index: int,
    attachment: dict,
    user_id: int
) -> bool:
    """
    Save attachment metadata to database.

    Args:
        course_id: Course identifier
        block_number: Block number (1-based)
        sub_block_index: Sub-block index (0-based)
        attachment: SubBlockAttachment dict with metadata
        user_id: User ID who uploaded the file

    Returns:
        True if saved successfully, False otherwise
    """
    from .db_models import SubBlockAttachment as AttachmentDB

    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Create attachment record
                new_attachment = AttachmentDB(
                    id=attachment["id"],
                    course_id=course_id,
                    block_number=block_number,
                    sub_block_index=sub_block_index,
                    filename=attachment["filename"],
                    original_filename=attachment["original_filename"],
                    file_type=attachment["file_type"],
                    storage_path=attachment["storage_path"],
                    storage_url=attachment["storage_url"],
                    mime_type=attachment["mime_type"],
                    size_bytes=attachment["size_bytes"],
                    uploaded_by=user_id,
                    width=attachment.get("width"),
                    height=attachment.get("height")
                )

                db.add(new_attachment)
                await db.commit()
                return True

            except Exception as e:
                print(f"[ERROR] Failed to save attachment: {e}")
                await db.rollback()
                return False


async def get_attachments(
    course_id: str,
    block_number: Optional[int] = None,
    sub_block_index: Optional[int] = None
) -> List[dict]:
    """
    Get attachments for a course, optionally filtered by block/sub-block.

    Args:
        course_id: Course identifier
        block_number: Optional block number filter (1-based)
        sub_block_index: Optional sub-block index filter (0-based)

    Returns:
        List of attachment dictionaries
    """
    from .db_models import SubBlockAttachment as AttachmentDB

    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                query = select(AttachmentDB).where(AttachmentDB.course_id == course_id)

                if block_number is not None:
                    query = query.where(AttachmentDB.block_number == block_number)

                if sub_block_index is not None:
                    query = query.where(AttachmentDB.sub_block_index == sub_block_index)

                result = await db.execute(query.order_by(AttachmentDB.uploaded_at.desc()))
                attachments = result.scalars().all()

                return [
                    {
                        "id": att.id,
                        "course_id": att.course_id,
                        "block_number": att.block_number,
                        "sub_block_index": att.sub_block_index,
                        "filename": att.filename,
                        "original_filename": att.original_filename,
                        "file_type": att.file_type,
                        "storage_path": att.storage_path,
                        "storage_url": att.storage_url,
                        "mime_type": att.mime_type,
                        "size_bytes": att.size_bytes,
                        "uploaded_at": att.uploaded_at.isoformat() if att.uploaded_at else None,
                        "width": att.width,
                        "height": att.height
                    }
                    for att in attachments
                ]

            except Exception as e:
                print(f"[ERROR] Failed to get attachments: {e}")
                return []


async def get_attachment_by_id(attachment_id: str) -> Optional[dict]:
    """
    Get attachment metadata by ID.

    Args:
        attachment_id: Attachment UUID

    Returns:
        Attachment dictionary or None if not found
    """
    from .db_models import SubBlockAttachment as AttachmentDB

    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(AttachmentDB).where(AttachmentDB.id == attachment_id)
                )
                att = result.scalar_one_or_none()

                if not att:
                    return None

                return {
                    "id": att.id,
                    "course_id": att.course_id,
                    "block_number": att.block_number,
                    "sub_block_index": att.sub_block_index,
                    "filename": att.filename,
                    "original_filename": att.original_filename,
                    "file_type": att.file_type,
                    "storage_path": att.storage_path,
                    "storage_url": att.storage_url,
                    "mime_type": att.mime_type,
                    "size_bytes": att.size_bytes,
                    "uploaded_at": att.uploaded_at.isoformat() if att.uploaded_at else None,
                    "width": att.width,
                    "height": att.height
                }

            except Exception as e:
                print(f"[ERROR] Failed to get attachment by ID: {e}")
                return None


async def delete_attachment(attachment_id: str) -> bool:
    """
    Delete attachment from database.

    Args:
        attachment_id: Attachment UUID

    Returns:
        True if deleted successfully, False otherwise
    """
    from .db_models import SubBlockAttachment as AttachmentDB

    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    delete(AttachmentDB).where(AttachmentDB.id == attachment_id)
                )
                await db.commit()
                return result.rowcount > 0

            except Exception as e:
                print(f"[ERROR] Failed to delete attachment: {e}")
                await db.rollback()
                return False


# ============================================================================
# COURSE CREATION PERMISSIONS (Role-based Access Control)
# ============================================================================

async def get_user_course_count(user_id: int) -> int:
    """
    Count how many courses a user has created.

    Args:
        user_id: User ID

    Returns:
        Number of courses created by the user
    """
    from sqlalchemy import func

    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(func.count(CourseSession.id))
                    .where(CourseSession.user_id == user_id)
                )
                count = result.scalar()
                return count if count is not None else 0

            except Exception as e:
                print(f"[ERROR] Failed to get user course count: {e}")
                return 0


CREATOR_COURSE_LIMIT = 10  # Maximum courses a creator can have

async def can_create_course(user_id: int) -> tuple[bool, str]:
    """
    Check if user can create a new course based on role and limits.

    Business Rules:
    - Consumers cannot create courses (only view public ones)
    - Creators can create up to CREATOR_COURSE_LIMIT courses

    Args:
        user_id: User ID

    Returns:
        Tuple of (can_create, error_message)
        - (True, "") if user can create
        - (False, "error message") if user cannot create
    """
    from .db_models import User

    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                # Get user
                result = await db.execute(
                    select(User).where(User.id == user_id)
                )
                user = result.scalar_one_or_none()

                if not user:
                    return False, "User not found"

                # Consumers cannot create courses
                if user.role == "consumer":
                    return False, (
                        "Only creators can create courses. "
                        "To become a creator, sign in with your work email. "
                        "Personal emails like Gmail only have consumer access to view public courses."
                    )

                # Creators limited to CREATOR_COURSE_LIMIT courses
                # Load unlimited users from config file
                unlimited_users = []
                try:
                    config_path = os.path.join(os.path.dirname(__file__), "..", "config", "unlimited_users.txt")
                    if os.path.exists(config_path):
                        with open(config_path, "r") as f:
                            for line in f:
                                line = line.strip()
                                if line and not line.startswith("#"):
                                    try:
                                        unlimited_users.append(int(line))
                                    except ValueError:
                                        pass
                except Exception as e:
                    print(f"[WARN] Could not load unlimited_users.txt: {e}")

                print(f"[DEBUG can_create_course] user_id={user_id}, unlimited_users={unlimited_users}, is_unlimited={user_id in unlimited_users}")

                if user.role == "creator" and user_id not in unlimited_users:
                    course_count = await get_user_course_count(user_id)
                    if course_count >= CREATOR_COURSE_LIMIT:
                        return False, (
                            f"You've reached the limit of {CREATOR_COURSE_LIMIT} courses (you currently have {course_count}). "
                            "To create a new course, please delete one of your existing courses first."
                        )

                return True, ""
            except Exception as e:
                print(f"[ERROR DB] Check course limits failed: {e}")
                return False, "System error checking course limits"


# ============================================================================
# INGESTION OPERATIONS (EXPERIMENTAL)
# ============================================================================

async def create_ingestion_session(course_id: str, user_id: int) -> dict:
    """
    Create a new ingestion session for a course.
    """
    import uuid

    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                session = IngestionSessionDB(
                    id=uuid.uuid4(),
                    course_id=course_id,
                    user_id=user_id,
                    status="pending",
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                db.add(session)
                await db.commit()
                await db.refresh(session)

                return {
                    "id": str(session.id),
                    "course_id": session.course_id,
                    "user_id": session.user_id,
                    "status": session.status,
                    "error_message": session.error_message
                }
            except Exception:
                await db.rollback()
                raise


async def get_ingestion_session(session_id: str, user_id: int) -> Optional[dict]:
    """
    Fetch a single ingestion session with ownership guard.
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionSessionDB).where(
                        IngestionSessionDB.id == session_id,
                        IngestionSessionDB.user_id == user_id
                    )
                )
                session = result.scalar_one_or_none()
                if not session:
                    return None
                return {
                    "id": str(session.id),
                    "course_id": session.course_id,
                    "user_id": session.user_id,
                    "status": session.status,
                    "error_message": session.error_message
                }
            except Exception:
                return None


async def update_ingestion_session_status(
    session_id: str,
    user_id: int,
    status: str,
    error_message: Optional[str] = None
) -> bool:
    """
    Update ingestion session status and optional error message.
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionSessionDB).where(
                        IngestionSessionDB.id == session_id,
                        IngestionSessionDB.user_id == user_id
                    )
                )
                session = result.scalar_one_or_none()
                if not session:
                    return False

                session.status = status
                session.error_message = error_message
                session.updated_at = datetime.utcnow()
                await db.commit()
                return True
            except Exception:
                await db.rollback()
                return False


async def create_ingestion_document(ingestion_session_id: str, doc_data: dict) -> dict:
    """
    Create a document record for an ingestion session.
    """
    import uuid

    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                document = IngestionDocumentDB(
                    id=uuid.uuid4(),
                    ingestion_session_id=ingestion_session_id,
                    filename=doc_data["filename"],
                    original_filename=doc_data["original_filename"],
                    storage_path=doc_data["storage_path"],
                    storage_url=doc_data["storage_url"],
                    mime_type=doc_data.get("mime_type"),
                    size_bytes=doc_data["size_bytes"],
                    page_count=doc_data.get("page_count"),
                    text_extracted=False,
                    toc_detected=False,
                    created_at=datetime.utcnow()
                )
                db.add(document)
                await db.commit()
                await db.refresh(document)

                return {
                    "id": str(document.id),
                    "ingestion_session_id": str(document.ingestion_session_id),
                    "original_filename": document.original_filename,
                    "filename": document.filename,
                    "storage_path": document.storage_path,
                    "storage_url": document.storage_url,
                    "mime_type": document.mime_type,
                    "size_bytes": document.size_bytes,
                    "page_count": document.page_count,
                    "text_extracted": document.text_extracted,
                    "toc_detected": document.toc_detected
                }
            except Exception:
                await db.rollback()
                raise


async def list_ingestion_documents(session_id: str, user_id: int) -> List[dict]:
    """
    List documents for a given ingestion session, with ownership guard.
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionDocumentDB)
                    .join(IngestionSessionDB, IngestionDocumentDB.ingestion_session_id == IngestionSessionDB.id)
                    .where(
                        IngestionSessionDB.id == session_id,
                        IngestionSessionDB.user_id == user_id
                    )
                )
                documents = result.scalars().all()
                return [
                    {
                        "id": str(doc.id),
                        "ingestion_session_id": str(doc.ingestion_session_id),
                        "original_filename": doc.original_filename,
                        "filename": doc.filename,
                        "storage_path": doc.storage_path,
                        "storage_url": doc.storage_url,
                        "mime_type": doc.mime_type,
                        "size_bytes": doc.size_bytes,
                        "page_count": doc.page_count,
                        "text_extracted": doc.text_extracted,
                        "toc_detected": doc.toc_detected
                    }
                    for doc in documents
                ]
            except Exception:
                return []


async def save_ingestion_summary(ingestion_session_id: str, summary: dict) -> bool:
    """
    Save or update ingestion summary JSON.
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionSummaryDB).where(
                        IngestionSummaryDB.ingestion_session_id == ingestion_session_id
                    )
                )
                existing = result.scalar_one_or_none()

                if existing:
                    existing.summary = summary
                    existing.updated_at = datetime.utcnow()
                else:
                    new_summary = IngestionSummaryDB(
                        ingestion_session_id=ingestion_session_id,
                        summary=summary,
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow()
                    )
                    db.add(new_summary)

                await db.commit()
                return True
            except Exception:
                await db.rollback()
                return False


async def get_ingestion_summary(ingestion_session_id: str, user_id: int) -> Optional[dict]:
    """
    Fetch ingestion summary JSON with ownership guard.
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionSummaryDB)
                    .join(IngestionSessionDB, IngestionSummaryDB.ingestion_session_id == IngestionSessionDB.id)
                    .where(
                        IngestionSummaryDB.ingestion_session_id == ingestion_session_id,
                        IngestionSessionDB.user_id == user_id
                    )
                )
                summary = result.scalar_one_or_none()
                if not summary:
                    return None
                return summary.summary
            except Exception:
                return None


async def update_ingestion_document_metadata(
    document_id: str,
    page_count: int,
    text_extracted: bool,
    toc_detected: bool
) -> bool:
    """
    Update ingestion document metadata after extraction.
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionDocumentDB).where(
                        IngestionDocumentDB.id == document_id
                    )
                )
                document = result.scalar_one_or_none()
                if not document:
                    return False

                document.page_count = page_count
                document.text_extracted = text_extracted
                document.toc_detected = toc_detected
                await db.commit()
                return True
            except Exception:
                await db.rollback()
                return False


async def replace_ingestion_artifacts(
    ingestion_session_id: str,
    user_id: int,
    artifacts: List[dict]
) -> bool:
    """
    Replace ingestion artifacts for a session (delete then insert).
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionSessionDB).where(
                        IngestionSessionDB.id == ingestion_session_id,
                        IngestionSessionDB.user_id == user_id
                    )
                )
                session = result.scalar_one_or_none()
                if not session:
                    return False

                await db.execute(
                    delete(IngestionArtifactDB).where(
                        IngestionArtifactDB.ingestion_session_id == ingestion_session_id
                    )
                )

                for artifact in artifacts:
                    db.add(
                        IngestionArtifactDB(
                            id=artifact["id"],
                            ingestion_session_id=ingestion_session_id,
                            document_id=artifact["document_id"],
                            artifact_type=artifact["artifact_type"],
                            page_number=artifact["page_number"],
                            bbox=artifact.get("bbox"),
                            caption=artifact.get("caption"),
                            artifact_metadata=artifact.get("metadata"),
                            storage_path=artifact["storage_path"],
                            storage_url=artifact["storage_url"],
                            mime_type=artifact.get("mime_type"),
                            size_bytes=artifact["size_bytes"],
                            width=artifact.get("width"),
                            height=artifact.get("height")
                        )
                    )

                await db.commit()
                return True
            except Exception:
                await db.rollback()
                return False


async def replace_ingestion_sections(
    ingestion_session_id: str,
    user_id: int,
    sections: List[dict]
) -> bool:
    """
    Replace ingestion sections for a session (delete then insert).
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionSessionDB).where(
                        IngestionSessionDB.id == ingestion_session_id,
                        IngestionSessionDB.user_id == user_id
                    )
                )
                session = result.scalar_one_or_none()
                if not session:
                    return False

                await db.execute(
                    delete(IngestionSectionDB).where(
                        IngestionSectionDB.ingestion_session_id == ingestion_session_id
                    )
                )

                for section in sections:
                    db.add(
                        IngestionSectionDB(
                            id=section["id"],
                            ingestion_session_id=ingestion_session_id,
                            document_id=section["document_id"],
                            section_order=section.get("section_order"),
                            title=section["title"],
                            level=section.get("level", 1),
                            page_start=section["page_start"],
                            page_end=section["page_end"],
                            summary=section.get("summary"),
                            key_points=section.get("key_points"),
                            full_text=section.get("full_text", "")
                        )
                    )

                await db.commit()
                return True
            except Exception:
                await db.rollback()
                return False


async def list_ingestion_sections(ingestion_session_id: str, user_id: int) -> List[dict]:
    """
    List sections for an ingestion session with ownership guard.
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionSectionDB)
                    .join(IngestionSessionDB, IngestionSectionDB.ingestion_session_id == IngestionSessionDB.id)
                    .where(
                        IngestionSessionDB.id == ingestion_session_id,
                        IngestionSessionDB.user_id == user_id
                    )
                    .order_by(IngestionSectionDB.section_order.asc())
                )
                sections = result.scalars().all()
                return [
                    {
                        "id": str(section.id),
                        "ingestion_session_id": str(section.ingestion_session_id),
                        "document_id": str(section.document_id),
                        "section_order": section.section_order,
                        "title": section.title,
                        "level": section.level,
                        "page_start": section.page_start,
                        "page_end": section.page_end,
                        "summary": section.summary,
                        "key_points": section.key_points,
                        "full_text": section.full_text
                    }
                    for section in sections
                ]
            except Exception:
                return []


async def get_latest_ingestion_sections_for_course(course_id: str, user_id: int) -> List[dict]:
    """
    Fetch sections for the most recent completed ingestion session for a course.
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionSessionDB)
                    .where(
                        IngestionSessionDB.course_id == course_id,
                        IngestionSessionDB.user_id == user_id,
                        IngestionSessionDB.status == "completed"
                    )
                    .order_by(IngestionSessionDB.updated_at.desc())
                    .limit(1)
                )
                session = result.scalar_one_or_none()
                if not session:
                    return []

                result = await db.execute(
                    select(IngestionSectionDB)
                    .where(IngestionSectionDB.ingestion_session_id == session.id)
                    .order_by(IngestionSectionDB.section_order.asc())
                )
                sections = result.scalars().all()
                return [
                    {
                        "id": str(section.id),
                        "ingestion_session_id": str(section.ingestion_session_id),
                        "document_id": str(section.document_id),
                        "section_order": section.section_order,
                        "title": section.title,
                        "level": section.level,
                        "page_start": section.page_start,
                        "page_end": section.page_end,
                        "summary": section.summary,
                        "key_points": section.key_points,
                        "full_text": section.full_text
                    }
                    for section in sections
                ]
            except Exception:
                return []

async def list_ingestion_artifacts(ingestion_session_id: str, user_id: int) -> List[dict]:
    """
    List artifacts for an ingestion session with ownership guard.
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionArtifactDB)
                    .join(IngestionSessionDB, IngestionArtifactDB.ingestion_session_id == IngestionSessionDB.id)
                    .where(
                        IngestionSessionDB.id == ingestion_session_id,
                        IngestionSessionDB.user_id == user_id
                    )
                )
                artifacts = result.scalars().all()
                return [
                    {
                        "id": str(artifact.id),
                        "ingestion_session_id": str(artifact.ingestion_session_id),
                        "document_id": str(artifact.document_id),
                        "artifact_type": artifact.artifact_type,
                        "page_number": artifact.page_number,
                        "bbox": artifact.bbox,
                        "caption": artifact.caption,
                        "metadata": artifact.artifact_metadata,
                        "storage_path": artifact.storage_path,
                        "storage_url": artifact.storage_url,
                        "mime_type": artifact.mime_type,
                        "size_bytes": artifact.size_bytes,
                        "width": artifact.width,
                        "height": artifact.height
                    }
                    for artifact in artifacts
                ]
            except Exception:
                return []


async def get_latest_ingestion_summary_for_course(course_id: str, user_id: int) -> Optional[dict]:
    """
    Fetch the most recent completed ingestion summary for a course.
    """
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                result = await db.execute(
                    select(IngestionSummaryDB)
                    .join(IngestionSessionDB, IngestionSummaryDB.ingestion_session_id == IngestionSessionDB.id)
                    .where(
                        IngestionSessionDB.course_id == course_id,
                        IngestionSessionDB.user_id == user_id,
                        IngestionSessionDB.status == "completed"
                    )
                    .order_by(IngestionSessionDB.updated_at.desc(), IngestionSummaryDB.updated_at.desc())
                    .limit(1)
                )
                summary = result.scalar_one_or_none()
                if not summary:
                    return None
                return summary.summary
            except Exception:
                return None


# ============================================================================
# CONTENT QUALITY METRICS
# ============================================================================

async def save_quality_metrics(metrics: Dict[str, Any]) -> bool:
    """
    Save content quality metrics for monitoring and analysis.
    
    Args:
        metrics: Dict containing quality metrics from generation
        
    Returns:
        True if saved successfully, False otherwise
    """
    from .db_models import ContentQualityLog
    
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                log_entry = ContentQualityLog(
                    course_id=metrics.get("course_id"),
                    block_number=metrics.get("block_number"),
                    sub_block_number=metrics.get("sub_block_number"),
                    sub_block_title=metrics.get("sub_block_title", "")[:500],
                    generation_time_ms=metrics.get("generation_time_ms"),
                    content_length=metrics.get("content_length"),
                    total_tokens=metrics.get("total_tokens"),
                    visual_count=metrics.get("visual_count", 0),
                    search_count=metrics.get("search_count", 0),
                    regenerated=metrics.get("regenerated", False),
                    has_examples=metrics.get("has_examples"),
                    code_block_count=metrics.get("code_block_count"),
                    heading_count=metrics.get("heading_count"),
                    pedagogical_clarity=metrics.get("pedagogical_clarity"),
                    example_quality=metrics.get("example_quality"),
                    flow_coherence=metrics.get("flow_coherence"),
                    visual_integration=metrics.get("visual_integration"),
                    code_explanability=metrics.get("code_explanability"),
                    overall_score=metrics.get("overall_score"),
                    weaknesses=metrics.get("weaknesses"),
                    model_used=metrics.get("model_used"),
                    prompt_version=metrics.get("prompt_version"),
                )
                db.add(log_entry)
                await db.commit()
                return True
            except Exception as e:
                print(f"[ERROR] Failed to save quality metrics: {e}")
                await db.rollback()
                return False


async def get_quality_trends(days: int = 7, course_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Get quality trends over time for monitoring dashboard.
    
    Args:
        days: Number of days to look back
        course_id: Optional filter by course
        
    Returns:
        Dict with aggregated quality metrics
    """
    from sqlalchemy import func

    from .db_models import ContentQualityLog
    
    async with _db_semaphore:
        async with AsyncSessionLocal() as db:
            try:
                cutoff = datetime.utcnow() - timedelta(days=days)
                
                query = select(
                    func.count(ContentQualityLog.id).label("total_generated"),
                    func.avg(ContentQualityLog.overall_score).label("avg_score"),
                    func.avg(ContentQualityLog.generation_time_ms).label("avg_time_ms"),
                    func.sum(ContentQualityLog.total_tokens).label("total_tokens"),
                    func.sum(func.cast(ContentQualityLog.regenerated, Integer)).label("regeneration_count"),
                ).where(ContentQualityLog.created_at >= cutoff)
                
                if course_id:
                    query = query.where(ContentQualityLog.course_id == course_id)
                
                result = await db.execute(query)
                row = result.one()
                
                return {
                    "period_days": days,
                    "total_generated": row.total_generated or 0,
                    "avg_score": round(float(row.avg_score or 0), 2),
                    "avg_time_ms": round(float(row.avg_time_ms or 0), 0),
                    "total_tokens": row.total_tokens or 0,
                    "regeneration_count": row.regeneration_count or 0,
                    "regeneration_rate": round((row.regeneration_count or 0) / max(row.total_generated, 1) * 100, 1),
                }
            except Exception as e:
                print(f"[ERROR] Failed to get quality trends: {e}")
                return {"error": str(e)}
