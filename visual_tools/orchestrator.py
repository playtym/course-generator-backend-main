"""
Visual content orchestrator - routes visual requests to appropriate tools.

This is the main entry point for visual content generation. It:
1. Routes requests based on visual type (mermaid, photo, diagram)
2. Calls specialized tools for each type
3. Returns markdown-formatted content
4. Handles errors gracefully
"""

import logging
from typing import Optional

from .mermaid_generator import generate_mermaid_code
from .openrouter_image import generate_image_openrouter
from .serper_search import search_image_serper

# Set up logging
logger = logging.getLogger(__name__)


def generate_alt_text(concept: str, context: str) -> str:
    """
    Generate descriptive alt text for accessibility.
    
    Args:
        concept: What the visual represents
        context: Additional context
        
    Returns:
        Descriptive alt text string
    """
    if context:
        return f"{concept} - {context}"
    return concept


async def add_visual_content(
    type: str,
    concept: str,
    context: str = ""
) -> Optional[str]:
    """
    Main entry point for visual content generation.
    
    Routes visual requests to appropriate tools and returns markdown.
    
    Args:
        type: Visual type - "mermaid", "photo", or "diagram"
        concept: What to visualize (e.g., "binary search tree")
        context: Additional context (e.g., "insert/delete operations")
        
    Returns:
        Markdown string ready to insert into content, or None if generation fails
        
    Examples:
        Mermaid: "```mermaid\\ngraph TD\\n...\\n```"
        Photo: "![Binary search tree](https://example.com/image.jpg)"
        Diagram: "![Convolution operation](https://cloudinary.com/diagram.png)"
    """
    try:
        if type == "mermaid":
            # Generate mermaid code using LLM
            logger.info(f"Generating mermaid diagram for: {concept}")
            code = await generate_mermaid_code(concept, context)
            
            if code:
                return f"```mermaid\n{code}\n```"
            else:
                logger.warning(f"Mermaid generation returned empty code for: {concept}")
                return None
                
        elif type == "photo":
            # Search for real-world image via Serper
            logger.info(f"Searching for image: {concept}")
            url = await search_image_serper(concept, context)
            
            if url:
                alt = generate_alt_text(concept, context)
                return f"![{alt}]({url})"
            else:
                logger.info(f"No suitable photo found for: {concept}")
                return None
                
        elif type == "diagram":
            # Generate custom illustration via OpenRouter (expensive)
            logger.info(f"Generating AI diagram for: {concept}")
            url = await generate_image_openrouter(concept, context)
            
            if url:
                alt = generate_alt_text(concept, context)
                return f"![{alt}]({url})"
            else:
                logger.warning(f"AI diagram generation failed for: {concept}")
                return None
                
        else:
            logger.error(f"Unknown visual type: {type}")
            return None
            
    except Exception as e:
        logger.error(f"Visual generation failed for {concept}: {e}", exc_info=True)
        # Fail gracefully - return None so agent can continue without visual
        return None
