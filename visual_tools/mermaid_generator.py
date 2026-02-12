"""
Mermaid diagram code generation using LLM.

Generates valid mermaid.js syntax for various diagram types:
- Flowcharts
- Sequence diagrams
- Class diagrams
- Architecture diagrams
"""

import asyncio
import logging
import os

# Import LLM client infrastructure
import sys
from typing import Optional

from dotenv import load_dotenv

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from utils.clients import get_client

load_dotenv()

logger = logging.getLogger(__name__)

# Initialize singleton client for mermaid generation
llm_client = get_client()


MERMAID_GENERATION_PROMPT = """You are an expert at creating mermaid.js diagrams for educational content.

Generate a clear, well-structured mermaid diagram for the following concept:

CONCEPT: {concept}
CONTEXT: {context}

GUIDELINES:
- Use appropriate diagram type (flowchart, sequence, class, etc.)
- Keep it concise and focused on the key concept
- Use clear, descriptive labels
- Avoid overcomplicated diagrams
- Ensure valid mermaid.js syntax

SIZE CONSTRAINTS (CRITICAL):
- Maximum WIDTH (horizontal nodes at same level): 6 nodes maximum
- Maximum DEPTH (vertical levels): 5-8 levels is acceptable
- Keep labels short (max 3-5 words per node)
- Prefer vertical layouts (TD - Top Down) to avoid horizontal sprawl
- Never create more than 6 parallel branches or nodes side-by-side
- If the concept requires more width, break it into sequential steps vertically instead

IMPORTANT: Return ONLY the mermaid code without the ```mermaid wrapper.
Do NOT include any explanation or additional text.

Example output format:
graph TD
    A[Start] --> B[Process]
    B --> C[Decision]
    C -->|Yes| D[End]
    C -->|No| B
"""


def _sync_llm_call(messages: list) -> str:
    """Synchronous LLM call - to be called via asyncio.to_thread()."""
    return llm_client.call_llm(messages)


async def generate_mermaid_code(concept: str, context: str = "") -> Optional[str]:
    """
    Generate mermaid diagram code using LLM.
    
    Args:
        concept: What to diagram (e.g., "binary search algorithm")
        context: Additional context (e.g., "showing recursive calls")
        
    Returns:
        Mermaid code string (without ```mermaid wrapper), or None if generation fails
    """
    try:
        # Build prompt
        prompt = MERMAID_GENERATION_PROMPT.format(
            concept=concept,
            context=context if context else "No additional context"
        )
        
        # Call LLM - use asyncio.to_thread to avoid blocking
        messages = [{"role": "user", "content": prompt}]
        response = await asyncio.to_thread(_sync_llm_call, messages)
        
        # Clean up response
        code = response.strip()
        
        # Remove markdown code fences if present
        if code.startswith("```mermaid"):
            code = code[len("```mermaid"):].strip()
        if code.startswith("```"):
            code = code[3:].strip()
        if code.endswith("```"):
            code = code[:-3].strip()
        
        # Basic validation - check if it has some mermaid keywords
        valid_keywords = ["graph", "flowchart", "sequenceDiagram", "classDiagram", 
                         "stateDiagram", "erDiagram", "gantt", "pie"]
        
        if not any(keyword in code for keyword in valid_keywords):
            logger.warning(f"Generated mermaid code doesn't appear valid: {code[:100]}")
            return None
            
        logger.info(f"Successfully generated mermaid diagram for: {concept}")
        return code
        
    except Exception as e:
        logger.error(f"Mermaid generation failed: {e}", exc_info=True)
        return None
