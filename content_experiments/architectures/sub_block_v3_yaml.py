"""
Sub-Block Content Generator - YAML Frontmatter Architecture (v3)

This version removes the JSON trap by using YAML frontmatter:

PASS 1 - Planning & Draft (YAML FORMAT):
- Single LLM call to generate markdown with YAML metadata header
- Content flows naturally as pure markdown (not constrained by JSON)
- Metadata (visual plan, search needs) in YAML frontmatter
- No agentic loop - just one call to get draft + visual plan

PASS 2 - Polish & Integrate:
- Execute all visual/search requests in parallel
- Single LLM call to polish content and integrate visuals
- Final content output

Key difference from v2:
- v2: Content generated inside JSON string (constrains writing)
- v3: Content generated as pure markdown with YAML header (liberates writing)

Expected benefits over v2:
- More natural, flowing content (no JSON syntax concerns)
- Better narrative quality and transitions
- LLM treats content as "teaching" not "data"
- Same speed (still 2-3 LLM calls)
"""

import asyncio
import logging
import re
from typing import Any, Dict, List

import yaml
from dotenv import load_dotenv

# Import singleton client
from utils.clients import get_client

# Import web search
from utils.web_search import web_search_claude_call

# Import visual tools
from visual_tools.orchestrator import add_visual_content

load_dotenv()

logger = logging.getLogger(__name__)

# Initialize singleton client
llm_client = get_client()


# ============================================================================
# PASS 1: PLANNING & DRAFT GENERATION (YAML FRONTMATTER)
# ============================================================================

PASS1_SYSTEM_PROMPT = """You are an expert teacher creating engaging educational content.

Your task is to write a complete lesson in markdown format with YAML frontmatter for metadata.

CRITICAL REQUIREMENT: You MUST begin your response with YAML frontmatter between --- markers. Do not skip the frontmatter.

OUTPUT FORMAT (REQUIRED STRUCTURE):
---
visual_plan:
  - type: diagram
    concept: "What to visualize"
    context: "Additional context"
    placement_marker: VISUAL_1
    rationale: "Why this visual helps"
  - type: mermaid
    concept: "Another visualization"
    context: "More context"
    placement_marker: VISUAL_2
    rationale: "Why needed"
needs_search: false
search_query: null
search_reason: null
---

# Your lesson content starts here

When you first encounter [topic], you might wonder...

[Natural flowing content with smooth transitions]

[[VISUAL_1]]

Building on what we just learned...

[[VISUAL_2]]

YAML FRONTMATTER RULES:
- visual_plan: Array of visual requests (max 2)
  - type: "mermaid" (flowcharts, architecture), "photo" (real examples), "diagram" (abstract concepts)
  - concept: Clear description of what to visualize
  - placement_marker: VISUAL_1, VISUAL_2 (use [[VISUAL_X]] in content to mark placement)
- needs_search: true only if you need current/specific information beyond your knowledge
- search_query/search_reason: Only if needs_search is true

CONTENT WRITING PHILOSOPHY:
You are a TEACHER, not a documentation writer. Your goal is to make complex concepts click.

AVOID:
❌ Starting with generic "X is important because..." intros
❌ Bullet lists of features without explanation
❌ Jumping between topics without transitions
❌ Dry, encyclopedic facts
❌ Multiple heading levels that create jarring jumps

INSTEAD:
✅ Start with a relatable scenario or question that hooks the learner
✅ Explain the "why" and "how", not just the "what"
✅ Use smooth transitions between concepts ("Now that we understand X, let's see how Y builds on it...")
✅ Tell the story of how the technology works mechanically
✅ Use conversational tone while maintaining technical accuracy
✅ Build concepts progressively, each idea flowing naturally into the next

STRUCTURE GUIDELINES:
- Use ## for major sections (sparingly - aim for 2-3 max)
- Use ### for subsections only when truly needed
- Prefer flowing paragraphs with **bold** and *italic* emphasis over excessive headers
- Include code examples if technical topic (concise, well-commented)
- Add real-world scenarios and analogies
- Aim for depth over breadth - explain concepts thoroughly

LENGTH:
- Appropriate depth for the topic (explain fully, don't rush)
- Typically 600-1000 words for substantive teaching
- Quality over brevity - ensure concepts are well explained

CRITICAL: Output ONLY the YAML frontmatter followed by markdown content. No other text."""


PASS2_SYSTEM_PROMPT = """You are an expert content editor polishing educational content.

Your task is to integrate visual content and enhance the lesson for maximum engagement.

You will receive:
1. Original draft content with [[VISUAL_1]], [[VISUAL_2]] markers
2. Generated visual markdown (or error messages for failed visuals)
3. Optional search results

OUTPUT FORMAT:
Return ONLY the final polished markdown content. No YAML, no JSON, no explanations.

INTEGRATION RULES:
- Replace [[VISUAL_X]] markers with the provided visual markdown
- If a visual failed, smoothly remove the marker and adjust surrounding text
- Integrate any search results naturally into the narrative
- Polish for flow and coherence
- Ensure text references and builds on visuals (avoid redundancy)
- Add smooth transitions if any feel abrupt
- Maintain the conversational teaching tone

ENHANCEMENT FOCUS:
- Strengthen weak transitions
- Add connective tissue between concepts
- Ensure the "story" of the concept flows naturally
- Fix any jarring jumps or topic switches
- Polish tone to be engaging yet professional

OUTPUT: Just the final markdown content, nothing else."""


# ============================================================================
# LLM CALL HELPER
# ============================================================================

def call_llm(messages: List[Dict], model: str = None) -> Dict:
    """
    Call LLM using singleton OpenRouter client.

    Returns:
        Dict with 'content' and 'tokens'
    """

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


# ============================================================================
# YAML FRONTMATTER PARSER
# ============================================================================

def parse_yaml_frontmatter(text: str) -> tuple[Dict[str, Any], str]:
    """
    Parse YAML frontmatter from markdown text.

    Returns:
        Tuple of (metadata_dict, content_markdown)
    """
    # Clean response - sometimes LLM adds markdown code blocks
    text = text.strip()
    if text.startswith("```"):
        # Remove opening ```
        text = text[3:].lstrip()
    if text.endswith("```"):
        # Remove closing ```
        text = text[:-3].rstrip()

    # Look for YAML frontmatter (between --- markers)
    pattern = r'^---\s*\n(.*?)\n---\s*\n(.*)$'
    match = re.match(pattern, text, re.DOTALL)

    if not match:
        # No frontmatter found - return empty metadata and full content
        logger.warning("No YAML frontmatter found in response")
        return {}, text

    yaml_str = match.group(1)
    content = match.group(2)

    try:
        metadata = yaml.safe_load(yaml_str)
        return metadata or {}, content
    except yaml.YAMLError as e:
        logger.error(f"Failed to parse YAML: {e}")
        # Return empty metadata but keep the content
        return {}, content


# ============================================================================
# TOOL EXECUTION
# ============================================================================

async def execute_search(query: str, reason: str, sub_block_title: str) -> str:
    """Execute web search."""
    print(f"\n{'='*70}")
    print("YAML-PASS: Executing Web Search")
    print(f"  Query: {query}")
    print(f"  Reason: {reason}")
    print(f"{'='*70}\n")

    logger.info(f"Web search: {query} (Reason: {reason})")

    try:
        search_prompt = f"""Find information about: {query}

Context: Gathering information for educational content about "{sub_block_title}"

Reason: {reason}

Please provide concise, relevant information that would be useful for teaching this topic."""

        response = web_search_claude_call(search_prompt)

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

    print(f"\n{'='*70}")
    print("YAML-PASS: Generating Visual")
    print(f"  Type: {visual_type.upper()}")
    print(f"  Concept: {concept}")
    print(f"  Marker: {marker}")
    print(f"{'='*70}\n")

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
# MAIN TWO-PASS GENERATION (YAML VERSION)
# ============================================================================

async def generate_sub_block_with_agent(
    sub_block_title: str,
    course_context: Dict[str, Any],
    block_context: Dict[str, Any],
    max_iterations: int = 8,  # Unused in two-pass, kept for interface compatibility
    model: str = None
) -> Dict[str, Any]:
    """
    Generate sub-block content using YAML frontmatter architecture.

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

    # =========================================================================
    # PASS 1: Generate draft and plan (YAML FRONTMATTER)
    # =========================================================================

    print(f"\n{'#'*70}")
    print("YAML-FRONTMATTER ARCHITECTURE: PASS 1 - Planning & Draft")
    print(f"{'#'*70}\n")

    pass1_user_message = f"""Create an engaging lesson for this sub-block:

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

Write the complete lesson with YAML frontmatter for metadata. Focus on engaging teaching, smooth transitions, and clear explanations."""

    pass1_messages = [
        {"role": "system", "content": PASS1_SYSTEM_PROMPT},
        {"role": "user", "content": pass1_user_message}
    ]

    pass1_response = call_llm(pass1_messages, model=model)
    total_tokens += pass1_response.get("tokens", 0)

    # Parse YAML frontmatter and content
    metadata, content_draft = parse_yaml_frontmatter(pass1_response["content"])

    visual_plan = metadata.get("visual_plan", [])
    needs_search = metadata.get("needs_search", False)
    search_query = metadata.get("search_query")
    search_reason = metadata.get("search_reason")

    print("Pass 1 Results:")
    print(f"  - Draft length: {len(content_draft)} chars")
    print(f"  - Visuals planned: {len(visual_plan)}")
    print(f"  - Needs search: {needs_search}")

    # =========================================================================
    # Execute tools in parallel
    # =========================================================================

    print(f"\n{'#'*70}")
    print("YAML-FRONTMATTER ARCHITECTURE: Tool Execution (Parallel)")
    print(f"{'#'*70}\n")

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

    print(f"\n{'#'*70}")
    print("YAML-FRONTMATTER ARCHITECTURE: PASS 2 - Polish & Integrate")
    print(f"{'#'*70}\n")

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
6. Strengthen transitions and narrative flow

Return ONLY the final polished markdown content."""

    pass2_messages = [
        {"role": "system", "content": PASS2_SYSTEM_PROMPT},
        {"role": "user", "content": pass2_user_message}
    ]

    pass2_response = call_llm(pass2_messages, model=model)
    total_tokens += pass2_response.get("tokens", 0)

    final_content = pass2_response["content"].strip()

    print("Pass 2 Results:")
    print(f"  - Final content length: {len(final_content)} chars")
    print(f"  - Total tokens used: {total_tokens}")

    logger.info(f"YAML-frontmatter content generation complete. Length: {len(final_content)}, Visuals: {visual_count}, Searches: {search_count}")

    return {
        "content": final_content,
        "visual_count": visual_count,
        "search_count": search_count,
        "visuals": visuals,
        "total_tokens": total_tokens
    }


# ============================================================================
# STANDALONE TEST
# ============================================================================

if __name__ == "__main__":

    # Test case matching the WebDriver example from user
    test_sub_block = "Understanding the WebDriver API and browser automation basics"
    test_course_context = {
        "topic": "Web Scraping with Selenium: From Setup to Production",
        "user_level": "beginner",
        "intent": "learn web scraping with Selenium",
        "is_technical": True,
        "user_responses": ["Learn Selenium basics", "Build production scrapers"],
        "questions": ["What do you want to learn?", "What will you build?"]
    }
    test_block_context = {
        "block_title": "Selenium Setup & Element Location Strategies",
        "block_preview": "Understanding WebDriver and finding elements"
    }

    async def run_test():
        print("\n" + "="*70)
        print("YAML-FRONTMATTER ARCHITECTURE TEST")
        print("="*70 + "\n")

        result = await generate_sub_block_with_agent(
            sub_block_title=test_sub_block,
            course_context=test_course_context,
            block_context=test_block_context
        )

        print("\n" + "="*70)
        print("FINAL RESULT")
        print("="*70)
        print(f"Content length: {len(result['content'])} chars")
        print(f"Visuals: {result['visual_count']}")
        print(f"Searches: {result['search_count']}")
        print(f"Total tokens: {result['total_tokens']}")
        print("\n--- CONTENT ---\n")
        print(result['content'])

    asyncio.run(run_test())
