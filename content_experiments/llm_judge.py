"""
LLM-as-Judge for evaluating sub-block content quality.

Uses Sonnet-4.5 via OpenRouter to score generated content on multiple dimensions.
Enhanced with rubric-based scoring and calibration examples for better discrimination.
"""

import json
import os
from typing import Any, Dict

import requests
from dotenv import load_dotenv

load_dotenv()

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
JUDGE_MODEL = "anthropic/claude-sonnet-4.5"


# Rubric-based scoring system for better discrimination
JUDGE_SYSTEM_PROMPT = """You are an expert educational content evaluator. Your job is to critically evaluate content quality using specific rubrics.

**IMPORTANT: Be a tough grader. Most content should score 3-4. Reserve 5 for truly exceptional work. A score of 5 means "could not be improved."**

## Scoring Rubrics (use these EXACTLY):

### 1. Pedagogical Clarity (1-5)
- **1 (Poor)**: Concepts are confusing, wrong, or unexplained. Reader learns nothing.
- **2 (Below Average)**: Some concepts explained but gaps in logic, missing prerequisites, or unclear terminology.
- **3 (Acceptable)**: Concepts are correct and explained, but explanation is generic/textbook-like. Could be clearer.
- **4 (Good)**: Clear explanations with logical progression. Builds understanding step-by-step. Minor areas for improvement.
- **5 (Excellent)**: Masterful teaching. Complex ideas made simple. Perfect progression. Anticipates confusion points.

### 2. Example Quality (1-5)
- **1 (Poor)**: No examples, or examples are wrong/confusing.
- **2 (Below Average)**: Examples exist but are trivial, irrelevant, or poorly explained.
- **3 (Acceptable)**: Examples are relevant but generic (e.g., "Hello World"). Don't fully illuminate the concept.
- **4 (Good)**: Practical, relevant examples that clarify concepts. Could use more variety or depth.
- **5 (Excellent)**: Perfect examples that are memorable, practical, and build on each other. Includes edge cases.

### 3. Flow/Coherence (1-5)
- **1 (Poor)**: Jumps randomly between topics. No logical structure.
- **2 (Below Average)**: Some structure but awkward transitions. Reader gets lost.
- **3 (Acceptable)**: Logical structure but transitions are mechanical ("Next, we'll discuss...").
- **4 (Good)**: Smooth flow with natural transitions. Each section builds on previous.
- **5 (Excellent)**: Seamless narrative flow. Reading feels effortless. Perfect pacing.

### 4. Visual Integration (1-5)
- **1 (Poor)**: No visuals when desperately needed, OR visuals that confuse.
- **2 (Below Average)**: Visuals present but don't add value or are poorly placed.
- **3 (Acceptable)**: Visuals are helpful but basic. Text doesn't reference them well.
- **4 (Good)**: Visuals enhance understanding. Well-placed and referenced in text.
- **5 (Excellent)**: Visuals are integral to learning. Perfect balance of text and visual. Could not teach as well without them.

### 5. Code Explanability (1-5 or null) - Technical topics only
- **1 (Poor)**: Code is wrong, unexplained, or copy-pasted without context.
- **2 (Below Average)**: Code works but no comments or explanation of what it does.
- **3 (Acceptable)**: Code explained but generically. Missing "why" behind design choices.
- **4 (Good)**: Well-commented code with clear explanations. Minor improvements possible.
- **5 (Excellent)**: Exemplary code with comments, explanations, and teaches best practices. Production-quality.

## Calibration Examples:

**Example of 3.0 content (Acceptable):**
"Variables store data. You can create a variable using the let keyword. For example: let x = 5. Variables can be numbers, strings, or booleans."
→ Correct but generic, no memorable examples, reads like documentation.

**Example of 5.0 content (Excellent):**
"Imagine you're organizing a party and need to track RSVPs. You could write each name on a sticky note, but variables are like labeled boxes instead—once you put 'guestCount' on the label, you can update what's inside (15... 16... 17 guests!) without losing track. Let's see this in action..."
→ Relatable scenario, builds intuition, memorable, progresses naturally.

## Response Format:
Respond ONLY with valid JSON (no markdown code blocks):
{
  "pedagogical_clarity": <score 1-5>,
  "example_quality": <score 1-5>,
  "flow_coherence": <score 1-5>,
  "visual_integration": <score 1-5>,
  "code_explanability": <score 1-5 or null>,
  "overall_score": <weighted average>,
  "strengths": ["strength1", "strength2"],
  "weaknesses": ["weakness1", "weakness2"],
  "improvement_suggestions": ["suggestion1", "suggestion2"],
  "reasoning": "<2-3 sentence critical justification explaining the scores>"
}"""


def judge_content(
    content: str,
    sub_block_title: str,
    is_technical: bool
) -> Dict[str, Any]:
    """
    Score generated content using LLM-as-judge with rubric-based evaluation.

    Args:
        content: Generated markdown content
        sub_block_title: Title of the sub-block
        is_technical: Whether this is a technical topic

    Returns:
        Dict with scores, reasoning, and improvement suggestions
    """

    user_prompt = f"""Critically evaluate this educational sub-block content using the rubrics above.

**Sub-block Title:** {sub_block_title}
**Is Technical:** {is_technical}

**Content to Evaluate:**
---
{content}
---

Remember:
- Be a tough grader. Most content is 3-4, not 5.
- Use the rubrics exactly as defined.
- Identify specific weaknesses, not generic praise.
- Provide actionable improvement suggestions.

Provide your evaluation as JSON only (no markdown formatting)."""

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json"
    }

    payload = {
        "model": JUDGE_MODEL,
        "messages": [
            {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt}
        ],
        "temperature": 0.3,
        "max_tokens": 2000
    }

    try:
        response = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            json=payload,
            headers=headers,
            timeout=45
        )
        response.raise_for_status()

        data = response.json()
        content_text = data["choices"][0]["message"]["content"]

        # Extract JSON from response (handle markdown code blocks if present)
        content_text = content_text.strip()
        if content_text.startswith("```json"):
            content_text = content_text[7:]
        if content_text.startswith("```"):
            content_text = content_text[3:]
        if content_text.endswith("```"):
            content_text = content_text[:-3]

        result = json.loads(content_text.strip())

        # Calculate overall score if not present
        if "overall_score" not in result:
            scores = [
                result.get("pedagogical_clarity", 3),
                result.get("example_quality", 3),
                result.get("flow_coherence", 3),
                result.get("visual_integration", 3),
            ]
            if is_technical and result.get("code_explanability") is not None:
                scores.append(result["code_explanability"])
            result["overall_score"] = round(sum(scores) / len(scores), 2)

        # Ensure all required keys exist
        result.setdefault("strengths", [])
        result.setdefault("weaknesses", [])
        result.setdefault("improvement_suggestions", [])
        result.setdefault("reasoning", "No reasoning provided")

        return result

    except Exception as e:
        print(f"Warning: LLM judge failed: {e}")
        # Return neutral scores if judge fails
        return {
            "pedagogical_clarity": 3.0,
            "example_quality": 3.0,
            "flow_coherence": 3.0,
            "visual_integration": 3.0,
            "code_explanability": 3.0 if is_technical else None,
            "overall_score": 3.0,
            "strengths": [],
            "weaknesses": ["Judge evaluation failed"],
            "improvement_suggestions": [],
            "reasoning": f"Judge failed: {str(e)}"
        }


async def judge_content_async(
    content: str,
    sub_block_title: str,
    is_technical: bool
) -> Dict[str, Any]:
    """Async wrapper for judge_content."""
    import asyncio
    return await asyncio.to_thread(judge_content, content, sub_block_title, is_technical)


def compare_content(
    content_a: str,
    content_b: str,
    sub_block_title: str,
    is_technical: bool
) -> Dict[str, Any]:
    """
    Compare two pieces of content and determine which is better.
    Useful for A/B testing prompts or models.

    Returns:
        Dict with winner ('A' or 'B'), scores for both, and reasoning
    """
    comparison_prompt = f"""Compare these two educational content pieces and determine which is better.

**Sub-block Title:** {sub_block_title}
**Is Technical:** {is_technical}

**Content A:**
---
{content_a[:3000]}
---

**Content B:**
---
{content_b[:3000]}
---

Evaluate both using the rubrics and determine which teaches the concept better.

Respond with JSON only:
{{
  "winner": "A" or "B",
  "score_a": {{"pedagogical_clarity": X, "example_quality": X, "flow_coherence": X, "overall": X}},
  "score_b": {{"pedagogical_clarity": X, "example_quality": X, "flow_coherence": X, "overall": X}},
  "reasoning": "Why the winner is better in 2-3 sentences"
}}"""

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json"
    }

    payload = {
        "model": JUDGE_MODEL,
        "messages": [
            {"role": "system", "content": "You are an expert educational content evaluator comparing two pieces of content."},
            {"role": "user", "content": comparison_prompt}
        ],
        "temperature": 0.3,
        "max_tokens": 1500
    }

    try:
        response = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            json=payload,
            headers=headers,
            timeout=45
        )
        response.raise_for_status()

        data = response.json()
        content_text = data["choices"][0]["message"]["content"]

        content_text = content_text.strip()
        if content_text.startswith("```json"):
            content_text = content_text[7:]
        if content_text.startswith("```"):
            content_text = content_text[3:]
        if content_text.endswith("```"):
            content_text = content_text[:-3]

        return json.loads(content_text.strip())

    except Exception as e:
        return {
            "winner": None,
            "error": str(e),
            "reasoning": "Comparison failed"
        }

