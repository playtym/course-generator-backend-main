"""
Sub-Block Content Generator Agent with Visual Content Capabilities.

This is an autonomous agent that generates content for a single sub-block with:
- Optional web search (max 1 per sub-block)
- Visual content integration (max 2 visuals per sub-block)
- Integrated planning approach (plan visuals before generating content)

The agent uses an agentic loop similar to module_planning_agent.py.
"""

import json
import logging
from typing import Any, Dict, List

from dotenv import load_dotenv

# Import LLM client and web search
from utils.clients import get_client
from utils.web_search import web_search_claude_call

# Import visual tools
from visual_tools.orchestrator import add_visual_content

load_dotenv()

logger = logging.getLogger(__name__)

# Initialize singleton client for agent reasoning
agent_client = get_client()


# ============================================================================
# SYSTEM PROMPT
# ============================================================================

SUB_BLOCK_AGENT_SYSTEM_PROMPT = """You are an expert content generator that creates educational sub-block content with integrated visual elements.

YOUR ROLE:
Generate complete markdown content for ONE sub-block with optionally integrated visuals.

AVAILABLE TOOLS:
1. **web_search**: Search the web for sub-block-specific information
   - Max 1 use per sub-block
   - Use for: current examples, specific technical details, real-world use cases
   
2. **add_visual_content**: Add a visual element (diagram/image)
   - Max 2 uses per sub-block
   - Types: "mermaid" (diagrams), "photo" (real images), "diagram" (AI-generated)
   - Use when visuals significantly enhance understanding
   
3. **finalize_content**: Signal that content generation is complete
   - Call when you've generated the full markdown content
   - You MUST call this tool to finish

INTEGRATED CONTENT PLANNING APPROACH:

**STEP 1 - Plan before generating:**
- Analyze which 0-2 concepts would benefit from visuals
- Decide visual types and placement points
- Plan content flow around these visuals
- Decide if you need web search for additional context

**STEP 2 - Generate with integration:**
- Write text that naturally leads to visuals
- Call add_visual_content() at planned points
- Reference visuals in surrounding text
- Build on what visuals show (avoid redundancy)

VISUAL DECISION FRAMEWORK:

```
IF concept is (flowchart OR architecture OR process):
    → type = "mermaid"

ELIF concept needs visualization:
    STEP 1: Try photo search first
    → Call add_visual_content(type="photo", ...)
    → If successful, use the photo
    
    STEP 2: If no suitable photos found:
    → Call add_visual_content(type="diagram", ...)
    → Use AI generation for custom illustration

ELSE:
    → No visual (text sufficient)
```

VISUAL GUIDELINES:
- Max 2 visuals per sub-block (STRICT LIMIT)
- Use when: complex spatial relationships, process flows, comparisons, dense concepts
- Avoid decorative/redundant visuals
- For non-mermaid: Try "photo" first, only use "diagram" if photos unsuitable
- Visuals should have clear pedagogical value

RESEARCH GUIDELINES:
- Max 1 web_search() per sub-block (STRICT LIMIT)
- Use for: current examples, specific technical details, real-world use cases
- Don't search for basic concepts you already know

CONTENT REQUIREMENTS:
- Length: Decide based on topic depth but ensure you explain the concept fully
- Style: Professional, dense content (no fluff)
- Structure: Natural flow with clear explanations
- Examples: Real-world, practical examples
- Code: If technical topic, include code examples with proper formatting
- Markdown: Use headers, lists, emphasis appropriately

WORKFLOW:
1. Analyze what content is needed
2. Decide on visuals (0-2) and search (0-1)
3. Execute searches if needed (call web_search tool)
4. Add visuals at planned points (call add_visual_content tool)
5. Generate complete markdown content
6. IMMEDIATELY call finalize_content with the complete content

CRITICAL:
- You MUST call finalize_content with the full markdown content to complete the task
- Do NOT just say you'll generate content - actually call finalize_content with the content
- After adding all visuals, your NEXT action must be calling finalize_content
- Track your tool usage: max 1 search, max 2 visuals
- Plan visuals BEFORE generating content for natural integration
- Text should reference and build on visuals, not repeat them"""


# ============================================================================
# TOOL DEFINITIONS
# ============================================================================

SUB_BLOCK_AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the web for sub-block-specific information. Max 1 use per sub-block. Use for current examples, technical details, or real-world use cases.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query"
                    },
                    "reason": {
                        "type": "string",
                        "description": "Why you need this information for this sub-block"
                    }
                },
                "required": ["query", "reason"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "add_visual_content",
            "description": "Add a visual element to the content. Max 2 uses per sub-block. Returns markdown for the visual or null if generation fails.",
            "parameters": {
                "type": "object",
                "properties": {
                    "type": {
                        "type": "string",
                        "enum": ["mermaid", "photo", "diagram"],
                        "description": "Visual type: 'mermaid' for diagrams/flowcharts, 'photo' for real-world images, 'diagram' for AI-generated illustrations"
                    },
                    "concept": {
                        "type": "string",
                        "description": "What to visualize (e.g., 'binary search tree operations')"
                    },
                    "context": {
                        "type": "string",
                        "description": "Additional context for the visual (e.g., 'showing insert and delete')"
                    }
                },
                "required": ["type", "concept"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "finalize_content",
            "description": "Signal that content generation is complete. Provide the full markdown content for the sub-block. You MUST call this tool to finish.",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "Complete markdown content for the sub-block, including any integrated visuals"
                    }
                },
                "required": ["content"]
            }
        }
    }
]


# ============================================================================
# TOOL IMPLEMENTATIONS
# ============================================================================

async def execute_web_search(query: str, reason: str, state: Dict) -> str:
    """Execute web search for sub-block-specific information."""
    
    # Check guardrail
    if state["search_count"] >= 1:
        return "ERROR: Maximum search limit (1) already reached for this sub-block."
    
    state["search_count"] += 1
    
    # Enhanced logging for visibility
    print(f"\n{'='*70}")
    print(f"AGENT DECISION: Web Search #{state['search_count']}")
    print(f"  Query: {query}")
    print(f"  Reason: {reason}")
    print(f"{'='*70}\n")
    
    logger.info(f"Web search #{state['search_count']}: {query} (Reason: {reason})")
    
    try:
        # Use Claude's web search
        search_prompt = f"""Find information about: {query}

Context: Gathering information for educational content about "{state['sub_block_title']}"

Reason: {reason}

Please provide concise, relevant information that would be useful for teaching this topic."""
        
        response = web_search_claude_call(search_prompt)
        
        # Extract text from response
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


async def execute_add_visual(
    visual_type: str,
    concept: str,
    context: str,
    state: Dict
) -> str:
    """Execute visual content generation."""
    
    # Check guardrail
    if state["visual_count"] >= 2:
        return "ERROR: Maximum visual limit (2) already reached for this sub-block."
    
    state["visual_count"] += 1
    
    # Enhanced logging for visibility
    print(f"\n{'='*70}")
    print(f"AGENT DECISION: Visual #{state['visual_count']}")
    print(f"  Type chosen: {visual_type.upper()}")
    print(f"  Concept: {concept}")
    print(f"  Context: {context if context else '(none)'}")
    print(f"  Remaining visuals: {2 - state['visual_count']}/2")
    print(f"{'='*70}\n")
    
    logger.info(f"Visual #{state['visual_count']}: type={visual_type}, concept={concept}")
    
    try:
        # Call visual tool orchestrator
        markdown = await add_visual_content(
            type=visual_type,
            concept=concept,
            context=context
        )
        
        if markdown:
            state["visuals"].append({
                "type": visual_type,
                "concept": concept,
                "context": context,
                "markdown": markdown
            })
            return f"Visual generated successfully. Markdown:\n\n{markdown}\n\nIntegrate this visual naturally into your content."
        else:
            return "Visual generation failed or no suitable content found. Continue without this visual."
            
    except Exception as e:
        logger.error(f"Visual generation failed: {e}")
        return f"Visual generation failed: {str(e)}"


async def execute_finalize(content: str, state: Dict) -> Dict[str, Any]:
    """Finalize content generation."""
    
    state["content"] = content
    state["completed"] = True
    
    logger.info(f"Content finalized. Length: {len(content)} chars, Visuals: {state['visual_count']}, Searches: {state['search_count']}")
    
    return {
        "content": content,
        "visual_count": state["visual_count"],
        "search_count": state["search_count"],
        "visuals": state["visuals"]
    }


# ============================================================================
# AGENT LOOP
# ============================================================================

async def generate_sub_block_with_agent(
    sub_block_title: str,
    course_context: Dict[str, Any],
    block_context: Dict[str, Any],
    max_iterations: int = 8,
    model: str = None
) -> Dict[str, Any]:
    """
    Run the sub-block agent to generate content with visual integration.
    
    Args:
        sub_block_title: Title of the sub-block
        course_context: Course-level context (topic, level, intent, etc.)
        block_context: Block-level context (block title, description, etc.)
        max_iterations: Maximum agent iterations
        
    Returns:
        Dict with:
            - content: Generated markdown content
            - visual_count: Number of visuals used
            - search_count: Number of searches performed
            - visuals: List of visual metadata
    """
    
    # Initialize state
    state = {
        "sub_block_title": sub_block_title,
        "course_context": course_context,
        "block_context": block_context,
        "search_count": 0,
        "visual_count": 0,
        "visuals": [],
        "content": "",
        "completed": False,
        "total_tokens": 0
    }
    
    # Build initial message
    user_responses = course_context.get("user_responses", [])
    questions = course_context.get("questions", [])
    
    user_clarifications = "\n".join([
        f"Q: {q}\nA: {r}"
        for q, r in zip(questions, user_responses)
    ]) if questions and user_responses else "No specific clarifications"
    
    is_technical = course_context.get("is_technical", False)
    
    initial_message = f"""Generate content for this sub-block:

SUB-BLOCK ASSIGNMENT:
Title: {sub_block_title}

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

---

Your task:
1. Plan your content and decide which visuals (0-2) to use
2. Optionally search for information (0-1 search max)
3. Generate markdown content with integrated visuals
4. Call finalize_content when done with the complete content

Start by thinking about what this sub-block should cover and whether visuals would help."""
    
    # Initialize conversation
    messages = [
        {"role": "system", "content": SUB_BLOCK_AGENT_SYSTEM_PROMPT},
        {"role": "user", "content": initial_message}
    ]
    
    iteration = 0
    
    while iteration < max_iterations and not state["completed"]:
        iteration += 1
        
        logger.info(f"Sub-block agent iteration {iteration}/{max_iterations}")
        
        try:
            # Call LLM with tools
            response = call_llm_with_tools(messages, SUB_BLOCK_AGENT_TOOLS, model=model)

            # Track tokens
            state["total_tokens"] += response.get("tokens", 0)

            # Display reasoning if present (even with tool calls)
            if response.get("content"):
                reasoning = response['content']
                print(f"\n{'-'*70}")
                print(f"AGENT THINKING (Iteration {iteration}):")
                print(f"{'-'*70}")
                print(reasoning)
                print(f"{'-'*70}\n")
                logger.info(f"Agent thinking: {reasoning[:200]}...")
            
            # Handle tool calls
            if response.get("tool_calls"):
                for tool_call in response["tool_calls"]:
                    tool_name = tool_call["function"]["name"]
                    tool_args = json.loads(tool_call["function"]["arguments"])

                    # Execute tool
                    if tool_name == "web_search":
                        query = tool_args.get("query")
                        reason = tool_args.get("reason", "No reason provided")
                        result = await execute_web_search(query, reason, state)

                        # Add to conversation
                        messages.append({
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [tool_call]
                        })
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call["id"],
                            "content": result
                        })

                    elif tool_name == "add_visual_content":
                        visual_type = tool_args.get("type")
                        concept = tool_args.get("concept")
                        context = tool_args.get("context", "")
                        result = await execute_add_visual(visual_type, concept, context, state)

                        # Add to conversation
                        messages.append({
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [tool_call]
                        })
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call["id"],
                            "content": result
                        })

                    elif tool_name == "finalize_content":
                        content = tool_args.get("content")
                        result = await execute_finalize(content, state)

                        # Add to conversation
                        messages.append({
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [tool_call]
                        })
                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call["id"],
                            "content": "Content finalized successfully."
                        })

                        # Break loop
                        break
            else:
                # No tool calls - agent provided text response only
                # Add it to conversation so agent doesn't repeat itself
                if response.get("content"):
                    messages.append({
                        "role": "assistant",
                        "content": response["content"]
                    })


        except Exception as e:
            logger.error(f"Agent iteration failed: {e}", exc_info=True)
            raise
    
    # Check if completed
    if not state["completed"]:
        raise Exception(f"Sub-block agent did not complete within {max_iterations} iterations")
    
    return {
        "content": state["content"],
        "visual_count": state["visual_count"],
        "search_count": state["search_count"],
        "visuals": state["visuals"],
        "total_tokens": state["total_tokens"]
    }


def call_llm_with_tools(messages: List[Dict], tools: List[Dict], model: str = None) -> Dict:
    """
    Call LLM with tools using OpenRouter API only.

    Args:
        messages: Conversation messages
        tools: Tool definitions
        model: Model to use (defaults to OPENROUTER_MODEL env var)

    Returns:
        Response with content, tool_calls, and tokens
    """
    import requests

    model_to_use = model or OPENROUTER_MODEL

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json"
    }

    payload = {
        "model": model_to_use,
        "messages": messages,
        "tools": tools,
        "temperature": 0.7
    }

    response = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        json=payload,
        headers=headers
    )

    if response.status_code != 200:
        print(f"OpenRouter error response: {response.text}")

    response.raise_for_status()

    data = response.json()
    choice = data["choices"][0]
    message = choice["message"]

    result = {}
    if message.get("tool_calls"):
        result["tool_calls"] = message["tool_calls"]
    if message.get("content"):
        result["content"] = message["content"]

    # Capture tokens from OpenRouter
    result["tokens"] = data.get("usage", {}).get("total_tokens", 0)

    return result
