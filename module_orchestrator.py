"""
Module Orchestrator for parallel content generation.

This orchestrator replaces the module planning agent with a simple function that:
1. Generates all sub-blocks in parallel (via sub-block agents)
2. Generates quiz based on course outline + generated content
3. Returns complete block content

No agentic loop - just clean async orchestration.
"""

import asyncio
import logging
import time
from typing import Any, Dict, List

from dotenv import load_dotenv

from models.content_models import BlockContent, BlockQuiz, SubBlockContent
from sub_block_agent import generate_sub_block_with_agent
from utils.clients import get_client

load_dotenv()

logger = logging.getLogger(__name__)

# Initialize client for quiz generation
# Initialize singleton client
agent_client = get_client()


async def orchestrate_module_content(
    block_number: int,
    block_title: str,
    block_preview: str,
    sub_block_titles: List[str],
    course_context: Dict[str, Any],
    course_id: str
) -> BlockContent:
    """
    Simple orchestrator for module content generation.

    Args:
        block_number: Block number (1-based)
        block_title: Title of the learning block
        block_preview: Learning objectives/preview from course outline
        sub_block_titles: List of sub-block titles from outline
        course_context: User context (topic, level, intent, responses, etc.)
        course_id: Course identifier

    Returns:
        Complete BlockContent object with all sub-blocks and quiz
    """
    print(f"\n{'='*70}")
    print(f"ORCHESTRATING BLOCK {block_number}: {block_title}")
    print(f"Sub-blocks: {len(sub_block_titles)}")
    print(f"{'='*70}\n")

    # STEP 1: Progressive sub-block generation (first one priority, then parallel)
    print(f"Starting progressive generation of {len(sub_block_titles)} sub-blocks...")

    # Build block context (includes preview for learning objectives)
    block_context = {
        "block_number": block_number,
        "block_title": block_title,
        "block_preview": block_preview
    }

    # Import DB function for progressive saving
    from database import pg_storage

    sub_blocks = []

    if len(sub_block_titles) > 0:
        # Generate FIRST sub-block (priority for immediate display)
        print(f"Generating sub-block 1/{len(sub_block_titles)}: {sub_block_titles[0]}")
        first_result = await generate_sub_block_with_agent(
            sub_block_title=sub_block_titles[0],
            course_context=course_context,
            block_context=block_context
        )

        # Save first sub-block immediately for progressive display
        await pg_storage.save_sub_block_progressive(
            course_id=course_id,
            block_number=block_number,
            sub_block_number=1,
            title=sub_block_titles[0],
            content=first_result["content"]
        )
        print("✓ Sub-block 1 saved and ready for display\n")

        # Log quality metrics if available
        await _log_quality_metrics(
            course_id=course_id,
            block_number=block_number,
            sub_block_number=1,
            title=sub_block_titles[0],
            result=first_result,
            generation_time_ms=0  # TODO: Add timing
        )

        sub_blocks.append(SubBlockContent(
            sub_block_number=1,
            title=sub_block_titles[0],
            content=first_result["content"]
        ))

        # Generate remaining sub-blocks sequentially (to avoid thread overflow)
        if len(sub_block_titles) > 1:
            print(f"Generating remaining {len(sub_block_titles) - 1} sub-blocks sequentially...")

            for i, title in enumerate(sub_block_titles[1:]):
                sub_block_number = i + 2  # Starting from 2
                print(f"Generating sub-block {sub_block_number}/{len(sub_block_titles)}: {title}")

                start_time = time.time()
                result = await generate_sub_block_with_agent(
                    sub_block_title=title,
                    course_context=course_context,
                    block_context=block_context
                )
                generation_time_ms = int((time.time() - start_time) * 1000)

                # Save immediately after generation
                await pg_storage.save_sub_block_progressive(
                    course_id=course_id,
                    block_number=block_number,
                    sub_block_number=sub_block_number,
                    title=title,
                    content=result["content"]
                )

                # Log quality metrics
                await _log_quality_metrics(
                    course_id=course_id,
                    block_number=block_number,
                    sub_block_number=sub_block_number,
                    title=title,
                    result=result,
                    generation_time_ms=generation_time_ms
                )

                sub_blocks.append(SubBlockContent(
                    sub_block_number=sub_block_number,
                    title=title,
                    content=result["content"]
                ))

                print(f"✓ Sub-block {sub_block_number} saved and ready for display\n")

            print(f"✓ All {len(sub_block_titles)} sub-blocks saved progressively\n")

    # STEP 2: Generate quiz based on outline + content
    print("Generating quiz from outline and content...")

    try:
        quiz = await generate_quiz_from_outline(
            block_title=block_title,
            block_preview=block_preview,
            sub_blocks=sub_blocks,
            course_context=course_context,
            course_id=course_id
        )
        print(f"✓ Quiz generated with {len(quiz.questions)} questions\n")
    except Exception as e:
        print(f"⚠️ Quiz generation failed: {e}")
        # Fallback to empty quiz to allow block completion
        quiz = BlockQuiz(questions=[])
        print("✓ Continuing with empty quiz to ensure block completion\n")

    # STEP 3: Return complete block content (DB will handle timestamps)
    block_content = BlockContent(
        block_number=block_number,
        block_title=block_title,
        sub_blocks=sub_blocks,
        quiz=quiz,
        generation_status="completed",
        error_message=None,
        generation_started_at=None,
        generation_completed_at=None
    )

    print(f"{'='*70}")
    print(f"✓ BLOCK {block_number} COMPLETE")
    print(f"{'='*70}\n")

    return block_content


async def generate_quiz_from_outline(
    block_title: str,
    block_preview: str,
    sub_blocks: List[SubBlockContent],
    course_context: Dict[str, Any],
    course_id: str
) -> BlockQuiz:
    """
    Generate quiz questions based on course outline objectives and generated content.

    Args:
        block_title: Title of the block
        block_preview: Learning objectives from the course outline
        sub_blocks: List of generated sub-blocks
        course_context: User context
        course_id: Course identifier

    Returns:
        BlockQuiz with 1-3 multiple-choice questions
    """
    # Build summary of sub-blocks (first 500 chars of each)
    sub_blocks_summary = "\n\n".join([
        f"**{sb.title}**\n{sb.content[:500]}..."
        for sb in sub_blocks
    ])

    # Build quiz generation prompt
    prompt = f"""Generate 1-3 multiple-choice quiz questions for this learning block.

**Block Title:** {block_title}

**Learning Objectives (from course outline):**
{block_preview}

**Sub-blocks covered:**
{sub_blocks_summary}

**Course Context:**
- Topic: {course_context.get('topic', 'Unknown')}
- User Level: {course_context.get('user_level', 'Beginner')}

**Requirements:**
1. Questions should test understanding of key concepts from the learning objectives
2. Questions must be answerable based on the generated content
3. Cover different sub-blocks when possible
4. Appropriate difficulty for user level: {course_context.get('user_level', 'Beginner')}
5. Each question should have 4 options (A, B, C, D)
6. Provide clear explanations for correct answers

Generate the quiz now."""

    messages = [{"role": "user", "content": prompt}]

    # Use Grok for quiz - Claude doesn't support strict JSON schema well via OpenRouter
    quiz = await asyncio.to_thread(
        agent_client.call_structured,
        messages,
        BlockQuiz,
        "x-ai/grok-4.1-fast"  # Model override
    )

    return quiz


# ============================================================================
# QUALITY METRICS LOGGING
# ============================================================================

async def _log_quality_metrics(
    course_id: str,
    block_number: int,
    sub_block_number: int,
    title: str,
    result: Dict[str, Any],
    generation_time_ms: int
) -> None:
    """
    Log quality metrics for a generated sub-block.
    
    Metrics are logged to database for monitoring and analysis.
    This runs async and failures are non-blocking.
    """
    try:
        from database import pg_storage
        
        quality_scores = result.get("quality_scores")
        validation_metrics = result.get("validation_metrics", {})
        
        metrics = {
            "course_id": course_id,
            "block_number": block_number,
            "sub_block_number": sub_block_number,
            "sub_block_title": title,
            "generation_time_ms": generation_time_ms,
            "content_length": validation_metrics.get("content_length", len(result.get("content", ""))),
            "visual_count": result.get("visual_count", 0),
            "search_count": result.get("search_count", 0),
            "total_tokens": result.get("total_tokens", 0),
            "regenerated": result.get("regenerated", False),
            "has_examples": validation_metrics.get("has_examples", False),
            "code_block_count": validation_metrics.get("code_block_count", 0),
            "heading_count": validation_metrics.get("heading_count", 0),
        }
        
        # Add quality scores if available
        if quality_scores:
            metrics.update({
                "pedagogical_clarity": quality_scores.get("pedagogical_clarity"),
                "example_quality": quality_scores.get("example_quality"),
                "flow_coherence": quality_scores.get("flow_coherence"),
                "visual_integration": quality_scores.get("visual_integration"),
                "code_explanability": quality_scores.get("code_explanability"),
                "overall_score": quality_scores.get("overall_score"),
                "weaknesses": quality_scores.get("weaknesses", []),
            })
        
        # Save to database (non-blocking)
        await pg_storage.save_quality_metrics(metrics)
        
        logger.info(f"Quality metrics logged for {course_id}/block{block_number}/sub{sub_block_number}")
        
    except Exception as e:
        # Non-blocking - just log the error
        logger.warning(f"Failed to log quality metrics: {e}")
