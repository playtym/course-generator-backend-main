"""
Sub-Block Content Generator - Two-Pass Architecture (v2)

This architecture optimizes for speed by reducing LLM round trips:

PASS 1 - Planning & Draft:
- Single LLM call to generate complete content draft
- Simultaneously decides on visuals and outputs structured JSON with visual requests
- No agentic loop - just one call to get draft + visual plan

PASS 2 - Polish & Integrate:
- Execute all visual/search requests in parallel
- Single LLM call to polish content and integrate visuals
- Final content output

Expected benefits:
- Fewer LLM calls (2-3 vs 4-8 in agentic)
- Parallel tool execution (visuals generated simultaneously)
- More predictable latency

Trade-offs:
- Less adaptive to search results (no iterative refinement)
- Visual decisions made upfront without seeing content flow
"""

import asyncio
import json
import logging
import os
import random
import re
from typing import Any, Dict, List, Optional, Set

from dotenv import load_dotenv
from pydantic import BaseModel, Field

# Import singleton client
from utils.clients import get_client

# Import web search (async version)
from utils.web_search import web_search_claude_call_async

# Import visual tools
from visual_tools.orchestrator import add_visual_content

load_dotenv()

logger = logging.getLogger(__name__)

# Initialize singleton client
llm_client = get_client()


# ============================================================================
# INGESTION SECTION SELECTION
# ============================================================================

class SectionSelectionPayload(BaseModel):
    """Structured payload for selecting relevant ingestion sections."""
    section_ids: List[str] = Field(default_factory=list)


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name, str(default))
    try:
        return int(value)
    except ValueError:
        return default


def _tokenize(text: str) -> Set[str]:
    tokens = re.findall(r"[a-zA-Z0-9]+", text.lower())
    return {token for token in tokens if len(token) > 2}


def _score_section(query_tokens: Set[str], section: Dict[str, Any]) -> int:
    text = " ".join([
        section.get("title", ""),
        section.get("summary", ""),
        " ".join(section.get("key_points", []))
    ])
    return len(query_tokens & _tokenize(text))


def _fallback_select_sections(
    sub_block_title: str,
    block_context: Dict[str, Any],
    sections: List[Dict[str, Any]],
    max_sections: int
) -> List[str]:
    query_text = " ".join([
        sub_block_title,
        block_context.get("block_title", ""),
        block_context.get("block_preview", "")
    ])
    query_tokens = _tokenize(query_text)
    scored = [
        (section, _score_section(query_tokens, section))
        for section in sections
    ]
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return [
        section.get("id")
        for section, _ in scored[:max_sections]
        if section.get("id")
    ]


async def _select_relevant_section_ids(
    sub_block_title: str,
    block_context: Dict[str, Any],
    sections: List[Dict[str, Any]],
    model: Optional[str]
) -> List[str]:
    if not sections:
        return []

    max_sections = max(1, _env_int("INGESTION_SUBBLOCK_MAX_SECTIONS", 4))
    selector_model = os.getenv("INGESTION_SECTION_SELECTOR_MODEL") or model or llm_client.default_model

    lines: List[str] = []
    for section in sections:
        section_id = section.get("id")
        if not section_id:
            continue
        title = section.get("title", "Untitled")
        summary = section.get("summary", "")
        key_points = section.get("key_points", [])
        line = f"- ID: {section_id}\n  Title: {title}\n  Summary: {summary}"
        if key_points:
            line += f"\n  Key Points: {', '.join(key_points)}"
        lines.append(line)

    if not lines:
        return []

    prompt = f"""Select the most relevant ingestion sections for this sub-block.

SUB-BLOCK: {sub_block_title}
BLOCK TITLE: {block_context.get('block_title', 'Unknown')}
LEARNING OBJECTIVES: {block_context.get('block_preview', 'Not specified')}

Available sections:
{chr(10).join(lines)}

Rules:
- Return up to {max_sections} section IDs.
- Use only the IDs provided above.
- If nothing fits, return an empty list.

Return ONLY JSON:
{{"section_ids": ["id-1", "id-2"]}}
"""
    messages = [{"role": "user", "content": prompt}]
    try:
        payload = await llm_client.call_structured_async(messages, SectionSelectionPayload, model=selector_model)
        valid_ids = {section.get("id") for section in sections if section.get("id")}
        return [section_id for section_id in payload.section_ids if section_id in valid_ids][:max_sections]
    except Exception:
        return _fallback_select_sections(sub_block_title, block_context, sections, max_sections)


def _format_full_text_sections(
    sections: List[Dict[str, Any]],
    selected_ids: List[str]
) -> str:
    if not sections or not selected_ids:
        return "No ingestion section text available."

    selected_set = set(selected_ids)
    ordered = sorted(
        [section for section in sections if section.get("id") in selected_set],
        key=lambda section: section.get("section_order") or 0
    )

    lines: List[str] = ["SELECTED FULL TEXT SECTIONS:"]
    for section in ordered:
        title = section.get("title", "Untitled")
        page_start = section.get("page_start")
        page_end = section.get("page_end")
        page_label = ""
        if page_start and page_end:
            page_label = f" (pages {page_start}-{page_end})"
        lines.append(f"\n[{section.get('id')}] {title}{page_label}")
        lines.append(section.get("full_text", ""))
    return "\n".join(lines).strip()


# ============================================================================
# QUALITY VALIDATION CONSTANTS
# ============================================================================

MIN_CONTENT_LENGTH = 400  # Minimum chars for meaningful content
MAX_CONTENT_LENGTH = 4000  # Maximum chars to avoid walls of text
QUALITY_THRESHOLD = 3.5  # Minimum average score for acceptance
QUALITY_SAMPLE_RATE = 0.1  # 10% sampling for production monitoring

# Patterns to detect good content characteristics
EXAMPLE_PATTERNS = [
    r'\bexample\b', r'\bfor instance\b', r'\bconsider\b', r'\bimagine\b',
    r'\blet\'s say\b', r'\bsuppose\b', r'\bsuch as\b', r'\blike when\b'
]
CODE_BLOCK_PATTERN = r'```[\w]*\n[\s\S]*?\n```'
HEADING_PATTERN = r'^#{1,3}\s+.+$'


# ============================================================================
# LIGHTWEIGHT QUALITY CHECKS (No LLM calls)
# ============================================================================

def validate_content_quality(
    content: str,
    sub_block_title: str,
    is_technical: bool
) -> Dict[str, Any]:
    """
    Perform lightweight quality checks without LLM calls.
    
    Returns:
        Dict with validation results:
            - passed: bool
            - issues: List of issues found
            - metrics: Dict of measured metrics
    """
    issues = []
    metrics = {}
    
    # 1. Content length check
    content_length = len(content)
    metrics["content_length"] = content_length
    
    if content_length < MIN_CONTENT_LENGTH:
        issues.append(f"Content too short: {content_length} chars (min: {MIN_CONTENT_LENGTH})")
    elif content_length > MAX_CONTENT_LENGTH:
        issues.append(f"Content too long: {content_length} chars (max: {MAX_CONTENT_LENGTH})")
    
    # 2. Example detection
    has_examples = any(re.search(pattern, content, re.IGNORECASE) for pattern in EXAMPLE_PATTERNS)
    metrics["has_examples"] = has_examples
    if not has_examples:
        issues.append("No examples detected - content may be too abstract")
    
    # 3. Code block check for technical content
    code_blocks = re.findall(CODE_BLOCK_PATTERN, content, re.MULTILINE)
    metrics["code_block_count"] = len(code_blocks)
    if is_technical and len(code_blocks) == 0:
        issues.append("Technical topic but no code blocks found")
    
    # 4. Structure check (headings)
    headings = re.findall(HEADING_PATTERN, content, re.MULTILINE)
    metrics["heading_count"] = len(headings)
    if len(headings) < 2:
        issues.append("Content lacks structure - fewer than 2 headings")
    
    # 5. Empty/placeholder check
    placeholder_patterns = [r'\[TODO\]', r'\[PLACEHOLDER\]', r'\[\[VISUAL_\d+\]\]', r'Lorem ipsum']
    for pattern in placeholder_patterns:
        if re.search(pattern, content, re.IGNORECASE):
            issues.append(f"Content contains placeholder: {pattern}")
    
    # 6. Title relevance (basic check)
    title_words = set(sub_block_title.lower().split())
    # Remove common words
    title_words -= {'the', 'a', 'an', 'of', 'to', 'and', 'in', 'for', 'is', 'with'}
    content_lower = content.lower()
    title_coverage = sum(1 for word in title_words if word in content_lower) / max(len(title_words), 1)
    metrics["title_coverage"] = round(title_coverage, 2)
    if title_coverage < 0.5:
        issues.append(f"Content may not cover the title topic well (coverage: {title_coverage:.0%})")
    
    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "metrics": metrics
    }


async def evaluate_with_llm_judge(
    content: str,
    sub_block_title: str,
    is_technical: bool
) -> Optional[Dict[str, Any]]:
    """
    Evaluate content using LLM judge (for sampling or quality gates).
    Returns None if judge fails or is skipped.
    """
    try:
        from content_experiments.llm_judge import judge_content_async
        return await judge_content_async(content, sub_block_title, is_technical)
    except Exception as e:
        logger.warning(f"LLM judge evaluation failed: {e}")
        return None


# ============================================================================
# PASS 1: PLANNING & DRAFT GENERATION
# ============================================================================

PASS1_SYSTEM_PROMPT = """You are an expert teacher creating engaging educational content.

Your task is to generate a COMPLETE content draft along with a visual content plan in a SINGLE response.

OUTPUT FORMAT (JSON):
{
    "thinking": "Brief analysis of what this sub-block needs",
    "content_draft": "Complete markdown content for the sub-block (full content, not placeholder)",
    "visual_plan": [
        {
            "type": "mermaid|photo|diagram",
            "concept": "What to visualize",
            "context": "Additional context",
            "placement_marker": "VISUAL_1",
            "rationale": "Why this visual helps"
        }
    ],
    "needs_search": false,
    "search_query": null,
    "search_reason": null
}

VISUAL DECISION FRAMEWORK:
- Max 2 visuals per sub-block
- Use "mermaid" for: flowcharts, architecture, processes, hierarchies
- Use "photo" for: real-world examples, physical objects, demonstrations
- Use "diagram" for: abstract concepts needing custom illustration (fallback if photo unsuitable)
- Only include visuals that significantly enhance understanding
- Mark placement in content_draft with [[VISUAL_1]], [[VISUAL_2]] markers

SEARCH DECISION:
- Only set needs_search=true if you need current/specific information not in your knowledge
- Most basic concepts don't need search
- If searching, provide specific query and reason

CONTENT WRITING PHILOSOPHY:
You are a TEACHER, not a documentation writer. Your goal is to make complex concepts click.

AVOID:
❌ Starting with generic "X is important because..." intros
❌ Bullet lists of features without explanation
❌ Jumping between topics without transitions
❌ Dry, encyclopedic facts
❌ Dense walls of text without clear organization

INSTEAD:
✅ Start with a relatable scenario or question that hooks the learner
✅ Explain the "why" and "how", not just the "what"
✅ Use smooth transitions between concepts
✅ Use clear, descriptive section headings to guide the reader
✅ Use conversational tone while maintaining accuracy
✅ Build concepts progressively, each idea flowing naturally into the next

STRUCTURE GUIDELINES:
- Use ## for major sections (aim for 3-5 sections to break up content)
- Use ### for subsections when breaking down complex topics
- Each section should focus on one key idea or concept
- Keep paragraphs concise (3-5 sentences max) for readability
- Use **bold** for key terms and *italic* for emphasis
- For technical topics: Include code examples (concise, well-commented)
- For non-technical topics: Use real-world scenarios, analogies, and examples
- Break up long explanations with headings rather than creating walls of text

LENGTH:
- Appropriate depth for the topic (explain fully, don't rush)
- Typically 600-900 words for substantive teaching
- Quality and clarity over brevity - ensure concepts are well explained
- Use section breaks to make longer content digestible

CRITICAL: Output ONLY valid JSON, no other text."""


PASS2_SYSTEM_PROMPT = """You are an expert content editor polishing educational content.

Your task is to integrate visual content and polish the draft into final content.

You will receive:
1. Original draft content with [[VISUAL_1]], [[VISUAL_2]] markers
2. Generated visual markdown (or error messages for failed visuals)
3. Optional search results

OUTPUT FORMAT:
Return ONLY the final polished markdown content. No JSON, no explanations.

INTEGRATION RULES:
- Replace [[VISUAL_X]] markers with the provided visual markdown
- If a visual failed, smoothly remove the marker and adjust surrounding text
- Polish the content for flow and coherence
- Ensure text references and builds on visuals (avoid redundancy)
- Add brief captions or references to visuals in surrounding text
- Maintain the educational quality and professional tone

OUTPUT: Just the final markdown content, nothing else."""


# ============================================================================
# LLM CALL HELPER
# ============================================================================

def _sync_llm_call(messages: List[Dict], model: str = None) -> Dict:
    """
    Synchronous LLM call - to be called via asyncio.to_thread().

    Returns:
        Dict with 'content' and 'tokens'
    """
    import requests

    model_to_use = model or llm_client.default_model

    headers = {
        "Authorization": f"Bearer {llm_client.api_key}",
        "Content-Type": "application/json"
    }

    payload = {
        "model": model_to_use,
        "messages": messages,
        "temperature": 0.7
    }

    response = requests.post(
        llm_client.base_url,
        json=payload,
        headers=headers
    )
    response.raise_for_status()

    data = response.json()
    choice = data["choices"][0]
    message = choice["message"]

    return {
        "content": message.get("content", ""),
        "tokens": data.get("usage", {}).get("total_tokens", 0)
    }


async def call_llm(messages: List[Dict], model: str = None) -> Dict:
    """
    Call LLM using singleton OpenRouter client (async wrapper).
    Uses asyncio.to_thread() to avoid blocking the event loop.
    Times out after 120 seconds to prevent hung requests.

    Returns:
        Dict with 'content' and 'tokens'
    """
    return await asyncio.wait_for(
        asyncio.to_thread(_sync_llm_call, messages, model),
        timeout=120,
    )


# ============================================================================
# TOOL EXECUTION
# ============================================================================

async def execute_search(query: str, reason: str, sub_block_title: str) -> str:
    """Execute web search."""
    logger.info("Web search: %s (Reason: %s)", query, reason)
    
    logger.info(f"Web search: {query} (Reason: {reason})")
    
    try:
        search_prompt = f"""Find information about: {query}

Context: Gathering information for educational content about "{sub_block_title}"

Reason: {reason}

Please provide concise, relevant information that would be useful for teaching this topic."""
        
        response = await web_search_claude_call_async(search_prompt)
        
        if hasattr(response, 'content'):
            result_text = ""
            for content_block in response.content:
                if hasattr(content_block, 'text'):
                    result_text += content_block.text + "\n"
            return result_text.strip()
        
        return str(response)
        
    except Exception as e:
        logger.error(f"Web search failed: {e}")
        return f"Search failed: {str(e)}"


async def execute_visual(visual_request: Dict) -> Dict:
    """Execute visual generation and return result."""
    visual_type = visual_request["type"]
    concept = visual_request["concept"]
    context = visual_request.get("context", "")
    marker = visual_request.get("placement_marker", "VISUAL")
    
    logger.info("Generating visual: type=%s, concept=%s, marker=%s", visual_type, concept, marker)
    
    logger.info(f"Generating visual: type={visual_type}, concept={concept}")
    
    try:
        markdown = await add_visual_content(
            type=visual_type,
            concept=concept,
            context=context
        )
        
        return {
            "marker": marker,
            "success": bool(markdown),
            "markdown": markdown if markdown else None,
            "error": None if markdown else "Visual generation failed or no suitable content found"
        }
        
    except Exception as e:
        logger.error(f"Visual generation failed: {e}")
        return {
            "marker": marker,
            "success": False,
            "markdown": None,
            "error": str(e)
        }


# ============================================================================
# MAIN TWO-PASS GENERATION
# ============================================================================

async def generate_sub_block_with_agent(
    sub_block_title: str,
    course_context: Dict[str, Any],
    block_context: Dict[str, Any],
    max_iterations: int = 8,  # Unused in two-pass, kept for interface compatibility
    model: str = None
) -> Dict[str, Any]:
    """
    Generate sub-block content using two-pass architecture.
    
    Args:
        sub_block_title: Title of the sub-block
        course_context: Course-level context (topic, level, intent, etc.)
        block_context: Block-level context (block title, description, etc.)
        max_iterations: Unused (kept for interface compatibility)
        model: Model to use (defaults to OPENROUTER_MODEL env var)
        
    Returns:
        Dict with:
            - content: Generated markdown content
            - visual_count: Number of visuals used
            - search_count: Number of searches performed
            - visuals: List of visual metadata
            - total_tokens: Total tokens used
    """
    
    total_tokens = 0
    visuals = []
    search_count = 0
    visual_count = 0
    
    # Build context
    user_responses = course_context.get("user_responses", [])
    questions = course_context.get("questions", [])
    
    user_clarifications = "\n".join([
        f"Q: {q}\nA: {r}"
        for q, r in zip(questions, user_responses)
    ]) if questions and user_responses else "No specific clarifications"
    
    is_technical = course_context.get("is_technical", False)
    ingestion_artifacts = course_context.get("ingestion_artifacts", [])
    ingestion_sections = course_context.get("ingestion_sections", [])
    ingestion_artifacts_text = course_context.get("ingestion_artifacts_text")
    if not ingestion_artifacts_text and ingestion_artifacts:
        from ingestion_experiments.context_formatter import format_ingestion_artifacts
        ingestion_artifacts_text = format_ingestion_artifacts(ingestion_artifacts)
    if not ingestion_artifacts_text:
        ingestion_artifacts_text = "No ingestion artifacts available."
    selected_section_ids: List[str] = []
    ingestion_section_text = "No ingestion section text available."
    if ingestion_sections:
        selected_section_ids = await _select_relevant_section_ids(
            sub_block_title,
            block_context,
            ingestion_sections,
            model
        )
        ingestion_section_text = _format_full_text_sections(ingestion_sections, selected_section_ids)

    # =========================================================================
    # PASS 1: Generate draft and plan
    # =========================================================================

    logger.info("Pass 1: planning & draft for '%s'", sub_block_title)

    pass1_user_message = f"""Generate content for this sub-block:

SUB-BLOCK: {sub_block_title}

COURSE CONTEXT:
- Topic: {course_context.get('topic', 'Unknown')}
- User Level: {course_context.get('user_level', 'Not specified (assume beginner)')}
- Intent: {course_context.get('intent', 'Not specified')}
- Is Technical: {is_technical} ({"Include code examples" if is_technical else "Use real-world scenarios instead of code"})

USER CLARIFICATIONS:
{user_clarifications}

BLOCK CONTEXT:
- Block Title: {block_context.get('block_title', 'Unknown')}
- Learning Objectives: {block_context.get('block_preview', 'Not specified')}

INGESTION FULL TEXT:
{ingestion_section_text}

AVAILABLE INGESTION ARTIFACTS:
{ingestion_artifacts_text}

Generate the complete content draft with visual plan. Output JSON only."""

    pass1_messages = [
        {"role": "system", "content": PASS1_SYSTEM_PROMPT},
        {"role": "user", "content": pass1_user_message}
    ]
    
    pass1_response = await call_llm(pass1_messages, model=model)
    total_tokens += pass1_response.get("tokens", 0)
    
    # Parse Pass 1 response
    try:
        # Clean response - sometimes LLM adds markdown code blocks
        content_text = pass1_response["content"].strip()
        if content_text.startswith("```json"):
            content_text = content_text[7:]
        if content_text.startswith("```"):
            content_text = content_text[3:]
        if content_text.endswith("```"):
            content_text = content_text[:-3]
        content_text = content_text.strip()
        
        pass1_data = json.loads(content_text)
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse Pass 1 JSON: {e}")
        logger.error(f"Raw content: {pass1_response['content'][:500]}")
        # Fallback: return the raw content as-is
        return {
            "content": pass1_response["content"],
            "visual_count": 0,
            "search_count": 0,
            "visuals": [],
            "total_tokens": total_tokens
        }
    
    content_draft = pass1_data.get("content_draft", "")
    visual_plan = pass1_data.get("visual_plan", [])
    needs_search = pass1_data.get("needs_search", False)
    search_query = pass1_data.get("search_query")
    search_reason = pass1_data.get("search_reason")
    
    logger.info("Pass 1 results: draft=%d chars, visuals=%d, search=%s", len(content_draft), len(visual_plan), needs_search)
    
    # =========================================================================
    # Execute tools in parallel
    # =========================================================================
    
    logger.info("Pass 1.5: executing tools in parallel")
    
    tasks = []
    
    # Add search task if needed
    search_result = None
    if needs_search and search_query:
        search_count = 1
    
    # Add visual tasks (max 2)
    visual_requests = visual_plan[:2]  # Enforce limit
    
    # Execute all in parallel
    async def execute_all():
        nonlocal search_result, visual_count
        
        results = {}
        
        # Create tasks
        if needs_search and search_query:
            search_task = asyncio.create_task(
                execute_search(search_query, search_reason or "", sub_block_title)
            )
        else:
            search_task = None
        
        visual_tasks = [
            asyncio.create_task(execute_visual(vr))
            for vr in visual_requests
        ]
        
        # Wait for search
        if search_task:
            search_result = await search_task
        
        # Wait for visuals
        visual_results = await asyncio.gather(*visual_tasks) if visual_tasks else []
        
        return visual_results
    
    visual_results = await execute_all()
    visual_count = len([v for v in visual_results if v.get("success")])
    
    # Track visuals metadata
    for i, vr in enumerate(visual_requests):
        if i < len(visual_results):
            result = visual_results[i]
            visuals.append({
                "type": vr["type"],
                "concept": vr["concept"],
                "context": vr.get("context", ""),
                "success": result.get("success", False),
                "markdown": result.get("markdown")
            })
    
    # =========================================================================
    # PASS 2: Polish and integrate
    # =========================================================================
    
    logger.info("Pass 2: polish & integrate")
    
    # Build visual integration context
    visual_integration_text = ""
    for result in visual_results:
        marker = result.get("marker", "VISUAL")
        if result.get("success") and result.get("markdown"):
            visual_integration_text += f"\n[[{marker}]] replacement:\n{result['markdown']}\n"
        else:
            visual_integration_text += f"\n[[{marker}]]: FAILED - {result.get('error', 'Unknown error')}. Remove marker and adjust text.\n"
    
    # Build Pass 2 message
    pass2_user_message = f"""Polish and integrate the following content:

ORIGINAL DRAFT:
{content_draft}

VISUAL CONTENT TO INTEGRATE:
{visual_integration_text if visual_integration_text else "No visuals requested."}

{"SEARCH RESULTS:" + chr(10) + search_result if search_result else ""}

INSTRUCTIONS:
1. Replace [[VISUAL_X]] markers with provided visual markdown
2. If a visual failed, smoothly remove the marker and adjust surrounding text
3. Integrate any search results naturally into the content
4. Polish for flow and coherence
5. Ensure text references visuals without being redundant

Return ONLY the final polished markdown content."""
    
    pass2_messages = [
        {"role": "system", "content": PASS2_SYSTEM_PROMPT},
        {"role": "user", "content": pass2_user_message}
    ]
    
    pass2_response = await call_llm(pass2_messages, model=model)
    total_tokens += pass2_response.get("tokens", 0)
    
    final_content = pass2_response["content"].strip()
    
    logger.info("Pass 2 results: content=%d chars, tokens=%d", len(final_content), total_tokens)
    
    # =========================================================================
    # QUALITY VALIDATION
    # =========================================================================
    
    # 1. Lightweight validation (always runs)
    validation = validate_content_quality(final_content, sub_block_title, is_technical)
    quality_scores = None
    regenerated = False
    
    if not validation["passed"]:
        logger.warning(f"Content validation issues for '{sub_block_title}': {validation['issues']}")

    
    # 2. LLM Judge evaluation (sampling or if validation failed)
    should_evaluate = (
        not validation["passed"] or  # Always evaluate if basic checks failed
        random.random() < QUALITY_SAMPLE_RATE  # 10% sampling for monitoring
    )
    
    if should_evaluate:
        logger.info("Running LLM quality judge for '%s'", sub_block_title)
        
        quality_scores = await evaluate_with_llm_judge(final_content, sub_block_title, is_technical)
        
        if quality_scores:
            overall_score = quality_scores.get("overall_score", 3.0)
            logger.info("Quality evaluation completed")  # details logged below
            logger.info("Quality scores: clarity=%s, examples=%s, flow=%s, overall=%s",
                quality_scores.get('pedagogical_clarity'), quality_scores.get('example_quality'),
                quality_scores.get('flow_coherence'), overall_score)
            
            # 3. Quality gate - regenerate if below threshold
            if overall_score < QUALITY_THRESHOLD:
                logger.warning(f"Content below quality threshold ({overall_score} < {QUALITY_THRESHOLD}), regenerating...")
                logger.warning("Score %.1f below threshold %.1f, attempting regeneration", overall_score, QUALITY_THRESHOLD)
                
                # Build feedback for regeneration
                feedback = f"""The previous content scored {overall_score}/5.0, which is below our quality threshold.

Issues identified:
- Weaknesses: {', '.join(quality_scores.get('weaknesses', ['Not specified']))}
- Suggestions: {', '.join(quality_scores.get('improvement_suggestions', ['Not specified']))}
- Reasoning: {quality_scores.get('reasoning', 'Not provided')}

Please generate improved content that addresses these issues."""
                
                # Regenerate with feedback (one attempt)
                regen_content = await _regenerate_with_feedback(
                    sub_block_title=sub_block_title,
                    course_context=course_context,
                    block_context=block_context,
                    feedback=feedback,
                    model=model
                )
                
                if regen_content:
                    # Validate regenerated content
                    regen_validation = validate_content_quality(regen_content, sub_block_title, is_technical)
                    if regen_validation["passed"] or len(regen_content) > len(final_content):
                        final_content = regen_content
                        regenerated = True
                        logger.info("Regeneration successful, new length: %d chars", len(final_content))
                    else:
                        logger.warning("Regeneration did not improve content, keeping original")
    
    logger.info(f"Two-pass content generation complete. Length: {len(final_content)}, Visuals: {visual_count}, Searches: {search_count}, Regenerated: {regenerated}")
    
    return {
        "content": final_content,
        "visual_count": visual_count,
        "search_count": search_count,
        "visuals": visuals,
        "total_tokens": total_tokens,
        "quality_scores": quality_scores,
        "validation_metrics": validation["metrics"],
        "regenerated": regenerated
    }


async def _regenerate_with_feedback(
    sub_block_title: str,
    course_context: Dict[str, Any],
    block_context: Dict[str, Any],
    feedback: str,
    model: str = None
) -> Optional[str]:
    """
    Regenerate content with quality feedback.
    Single attempt, no visuals/search for speed.
    
    Returns:
        Regenerated content string, or None if failed
    """
    try:
        is_technical = course_context.get("is_technical", False)
        
        regen_prompt = f"""You are regenerating educational content based on quality feedback.

SUB-BLOCK: {sub_block_title}

COURSE CONTEXT:
- Topic: {course_context.get('topic', 'Unknown')}
- User Level: {course_context.get('user_level', 'beginner')}
- Is Technical: {is_technical}

BLOCK CONTEXT:
- Block Title: {block_context.get('block_title', 'Unknown')}

QUALITY FEEDBACK:
{feedback}

Generate IMPROVED content that addresses the feedback. Focus on:
1. Clear, beginner-friendly explanations
2. Practical, memorable examples
3. Smooth flow and transitions
4. Appropriate structure with headings

Output ONLY the markdown content, no JSON or explanations."""

        messages = [
            {"role": "system", "content": "You are an expert teacher improving educational content based on feedback."},
            {"role": "user", "content": regen_prompt}
        ]
        
        response = await call_llm(messages, model=model)
        content = response.get("content", "").strip()
        
        return content if len(content) > MIN_CONTENT_LENGTH else None
        
    except Exception as e:
        logger.error(f"Regeneration failed: {e}")
        return None
