"""
Content generation orchestration layer.

This module handles:
1. Orchestrating parallel block generation (2 blocks at a time after Block 1)
2. Each block generates sub-blocks in parallel via module orchestrator
3. Managing generation progress and status
4. Error handling and retries
5. Storing results in PostgreSQL
"""

import asyncio
from typing import Any, Dict, List, Optional

from database import pg_storage
from models.content_models import BlockContent, BlockQuiz, QuizQuestion, SubBlockContent
from models.scoping_models import CourseOutline, LearningBlock
from module_orchestrator import orchestrate_module_content

# Semaphore to limit concurrent DB operations (already defined in pg_storage)
MAX_CONCURRENT_DB_OPS = 15
_db_semaphore = asyncio.Semaphore(MAX_CONCURRENT_DB_OPS)


# ============================================================================
# PARALLEL CONTENT GENERATION
# ============================================================================

async def generate_block_with_retry(
    block: LearningBlock,
    course_context: Dict[str, Any],
    course_id: str,
    max_retries: int = 1
) -> BlockContent:
    """
    Generate content for one block with retry logic (async).

    Args:
        block: LearningBlock from course outline
        course_context: User context dict
        course_id: Course identifier
        max_retries: Maximum number of retries (default: 1)

    Returns:
        BlockContent: Generated content

    Raises:
        Exception: If generation fails after all retries
    """
    block_number = block.block_number
    block_title = block.title


    # Update status to generating (with semaphore protection)
    async with _db_semaphore:
        await pg_storage.update_block_status(
            course_id=course_id,
            block_number=block_number,
            status="generating"
        )

    attempts = 0
    last_error = None

    while attempts <= max_retries:
        try:
            # Run the module orchestrator (parallel sub-block generation)
            block_content = await orchestrate_module_content(
                block_number=block.block_number,
                block_title=block.title,
                block_preview=block.preview,
                sub_block_titles=block.sub_blocks,
                course_context=course_context,
                course_id=course_id
            )

            # Store the completed block (with semaphore protection)
            async with _db_semaphore:
                await pg_storage.complete_block_content(course_id, block_content)


            return block_content

        except Exception as e:
            last_error = e
            attempts += 1

            if attempts <= max_retries:
                pass
            else:
                # All retries exhausted
                error_message = f"Failed after {max_retries + 1} attempts: {str(last_error)}"

                # Mark as error in storage (with semaphore protection)
                async with _db_semaphore:
                    await pg_storage.update_block_status(
                        course_id=course_id,
                        block_number=block_number,
                        status="error",
                        error_message=error_message
                    )

                # Re-raise the exception
                raise Exception(error_message) from last_error


async def generate_all_blocks_parallel(
    course_id: str,
    outline: CourseOutline,
    course_context: Dict[str, Any],
    max_workers: int = 1
) -> Dict[str, Any]:
    """
    Generate content for blocks with progressive loading:
    1. Block 1 generates first (priority for immediate user access)
    2. Remaining blocks generate in batches of max_workers concurrently

    Args:
        course_id: Course identifier
        outline: CourseOutline with learning blocks (Pydantic model)
        course_context: User context (topic, level, intent, responses, questions)
        max_workers: Maximum number of parallel workers for remaining blocks (default: 1)

    Returns:
        Dict with generation summary (completed, failed, total)
    """
    # Outline is always a Pydantic model
    learning_blocks = outline.learning_blocks

    completed = 0
    failed = 0
    errors = []

    # STEP 1: Generate Block 1 first (priority for immediate display)
    if len(learning_blocks) > 0:
        block_1 = learning_blocks[0]

        try:
            result = await generate_block_with_retry(block_1, course_context, course_id)
            completed += 1
        except Exception as e:
            failed += 1
            errors.append({
                "block_number": block_1.block_number,
                "block_title": block_1.title,
                "error": str(e)
            })

    # STEP 2: Generate remaining blocks in batches of max_workers
    remaining_blocks = learning_blocks[1:]

    if remaining_blocks:
        # Process blocks in batches
        for i in range(0, len(remaining_blocks), max_workers):
            batch = remaining_blocks[i:i+max_workers]

            # Create tasks for this batch
            tasks = [
                generate_block_with_retry(block, course_context, course_id)
                for block in batch
            ]

            # Wait for this batch to complete
            batch_results = await asyncio.gather(*tasks, return_exceptions=True)

            # Process batch results
            for block, result in zip(batch, batch_results):
                if isinstance(result, Exception):
                    failed += 1
                    errors.append({
                        "block_number": block.block_number,
                        "block_title": block.title,
                        "error": str(result)
                    })
                else:
                    completed += 1

    return {
        "status": "completed" if failed == 0 else "partial",
        "total_blocks": len(learning_blocks),
        "completed": completed,
        "failed": failed,
        "errors": errors
    }


# ============================================================================
# CONTENT RETRIEVAL
# ============================================================================

async def get_block_content_safe(course_id: str, block_number: int, user_id: int) -> Optional[BlockContent]:
    """
    Safely retrieve block content from PostgreSQL (supports progressive loading).

    Args:
        course_id: Course identifier
        block_number: Block number (1-based)
        user_id: User ID for ownership verification

    Returns:
        BlockContent Pydantic model with completed sub-blocks (partial or complete), None if no content exists
    """
    # CRITICAL: Pass user_id for ownership verification
    block_data = await pg_storage.get_block_content(course_id, block_number, user_id)

    if not block_data:
        return None

    # Get all sub-blocks (filter to only completed ones for progressive display)
    all_sub_blocks = block_data.get("sub_blocks", [])
    completed_sub_blocks = [sb for sb in all_sub_blocks if sb.get("status") == "completed"]

    # If no completed sub-blocks yet, return None
    if not completed_sub_blocks:
        return None

    # Convert dict to BlockContent Pydantic model
    try:
        # Convert quiz questions from database format to Pydantic model
        quiz_data = block_data.get("quiz")
        if quiz_data and quiz_data.get("questions"):
            quiz_questions = []
            for q in quiz_data["questions"]:
                # Convert correct_answer from letter (A-D) to index (0-3)
                correct_answer_letter = q["correct_answer"]
                correct_answer_index = ord(correct_answer_letter) - ord('A')

                quiz_questions.append(QuizQuestion(
                    question=q["question_text"],
                    options=q["options"],
                    correct_answer_index=correct_answer_index,
                    explanation=q["explanation"]
                ))
            quiz = BlockQuiz(questions=quiz_questions)
        else:
            # No quiz yet - create empty quiz to satisfy validation
            quiz = BlockQuiz(questions=[
                QuizQuestion(
                    question="Placeholder question",
                    options=["A", "B", "C", "D"],
                    correct_answer_index=0,
                    explanation="Placeholder"
                )
            ])

        # Determine generation status (partial vs completed)
        block_status = block_data.get("status", "generating")
        generation_status = "completed" if block_status == "completed" else "partial"

        return BlockContent(
            block_number=block_data["block_number"],
            block_title=block_data["title"],
            sub_blocks=[
                SubBlockContent(
                    sub_block_number=sb["sub_block_number"],
                    title=sb["title"],
                    content=sb["content"]
                )
                for sb in completed_sub_blocks
            ],
            quiz=quiz,
            generation_status=generation_status,
            error_message=None,
            generation_started_at=None,
            generation_completed_at=None
        )
    except Exception:
        import traceback
        traceback.print_exc()
        return None


async def get_generation_status(course_id: str, user_id: int) -> Optional[Dict]:
    """
    Get real-time generation status for a course from PostgreSQL.

    Args:
        course_id: Course identifier
        user_id: User ID for ownership verification

    Returns:
        Status dict with progress info, or None if course not found
    """
    course_data = await pg_storage.get_course_content(course_id, user_id)

    if not course_data:
        return None

    # Count blocks by status
    blocks = course_data.get("blocks", [])
    total_blocks = len(blocks)
    completed_blocks = sum(1 for b in blocks if b.get("status") == "completed")
    failed_blocks = sum(1 for b in blocks if b.get("status") == "error")
    generating_blocks = sum(1 for b in blocks if b.get("status") == "generating")
    pending_blocks = sum(1 for b in blocks if b.get("status") == "pending")

    # Build detailed block status with sub-block counts
    block_statuses = {}
    for block in blocks:
        sub_blocks = block.get("sub_blocks", [])
        block_statuses[str(block["block_number"])] = {
            "status": block.get("status", "pending"),
            "title": block.get("title", ""),
            "error_message": block.get("error_message"),
            "sub_blocks_completed": len(sub_blocks),  # Number of sub-blocks saved
            "has_content": len(sub_blocks) > 0  # True if at least one sub-block is ready
        }

    return {
        "course_id": course_id,
        "topic": course_data.get("topic", "Unknown"),
        "course_title": course_data.get("course_title", "Untitled"),
        "total_blocks": total_blocks,
        "completed_blocks": completed_blocks,
        "failed_blocks": failed_blocks,
        "generating_blocks": generating_blocks,
        "pending_blocks": pending_blocks,
        "is_complete": total_blocks > 0 and completed_blocks == total_blocks and failed_blocks == 0,
        "blocks": block_statuses
    }


# ============================================================================
# QUIZ SUBMISSION AND SCORING
# ============================================================================

async def submit_quiz_answers(
    course_id: str,
    block_number: int,
    answers: List[int],
    user_id: int
) -> Dict[str, Any]:
    """
    Submit quiz answers and get scored results (async).

    Args:
        course_id: Course identifier
        block_number: Block number (1-based)
        answers: List of answer indices (0-3) for each question
        user_id: User ID for ownership verification

    Returns:
        Dict with score, results, and explanations

    Raises:
        ValueError: If block not found, quiz incomplete, or answer count mismatch
    """
    # Get block content from PostgreSQL - CRITICAL: Pass user_id for ownership verification
    block_data = await pg_storage.get_block_content(course_id, block_number, user_id)

    if not block_data:
        raise ValueError(f"Block {block_number} not found for course {course_id}")

    if block_data.get("status") != "completed":
        raise ValueError(f"Block {block_number} is not complete yet (status: {block_data.get('status')})")

    quiz_data = block_data.get("quiz")

    if not quiz_data or not quiz_data.get("questions"):
        raise ValueError(f"Block {block_number} has no quiz questions")

    questions = quiz_data["questions"]

    if len(answers) != len(questions):
        raise ValueError(
            f"Expected {len(questions)} answers, got {len(answers)}"
        )

    # Score the quiz
    results = []
    correct_count = 0

    for i, (question, answer) in enumerate(zip(questions, answers)):
        # correct_answer is stored as string like "A", "B", "C", "D"
        # Convert to index (0-3)
        correct_answer_letter = question["correct_answer"]
        correct_answer_index = ord(correct_answer_letter) - ord('A')

        is_correct = (answer == correct_answer_index)

        if is_correct:
            correct_count += 1

        results.append({
            "question_index": i,
            "question": question["question_text"],
            "selected": answer,
            "correct_answer": correct_answer_index,
            "correct": is_correct,
            "explanation": question["explanation"]
        })

    # Calculate score
    total_questions = len(questions)
    percentage = (correct_count / total_questions * 100) if total_questions > 0 else 0

    return {
        "success": True,
        "block_number": block_number,
        "score": correct_count,
        "total": total_questions,
        "percentage": round(percentage, 1),
        "results": results
    }


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def build_course_context_from_state(state: Dict) -> Dict[str, Any]:
    """
    Build course context dict from course state.

    Args:
        state: Course state from get_course_state (includes _is_technical from DB column)

    Returns:
        Course context dict for module agents
    """
    extracted_entities = state.get("extracted_entities")
    user_responses = state.get("user_responses", [])
    clarification_questions = state.get("clarification_questions")

    # Handle both Pydantic model and dict (from database deserialization)
    if clarification_questions:
        if isinstance(clarification_questions, dict):
            questions = clarification_questions.get("questions", [])
        else:
            questions = clarification_questions.questions
    else:
        questions = []

    # Handle extracted_entities - both Pydantic model and dict
    # Note: is_technical comes from DB column, not from extracted_entities
    if extracted_entities:
        if isinstance(extracted_entities, dict):
            topic = extracted_entities.get("topic", "Unknown")
            user_level = extracted_entities.get("current_user_level", "Not specified")
            intent = extracted_entities.get("intent", "Not specified")
        else:
            topic = extracted_entities.topic
            user_level = extracted_entities.current_user_level or "Not specified"
            intent = extracted_entities.intent or "Not specified"
    else:
        topic = "Unknown"
        user_level = "Not specified"
        intent = "Not specified"

    # Get is_technical from database column (single source of truth)
    is_technical = state.get("_is_technical", False)

    return {
        "topic": topic,
        "user_level": user_level,
        "intent": intent,
        "is_technical": is_technical,
        "user_responses": user_responses,
        "questions": questions,
        # ingestion_summary is injected by run_content_generation_in_background
        # after fetching sections from the DB; default to None so callers don't break.
        "ingestion_summary": state.get("ingestion_summary"),
    }
