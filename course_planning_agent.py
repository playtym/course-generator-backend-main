"""
Course Planning Agent - Simple agent with tools and safety guardrails.

Purpose: Takes complete ScopingOutput and generates a detailed course outline.

Architecture:
- Standard agent pattern with natural tool-calling loop
- Tools: web_search, generate_outline
- Safety: Max 5 searches, max 10 agent turns
- Terminates when generate_outline is called or limits exceeded
"""

import json
import os
import uuid
from typing import Dict, List, Optional, TypedDict

import requests
from dotenv import load_dotenv
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from models.scoping_models import CourseOutline
from prompts import COURSE_OUTLINE_PROMPT

# Import from scoping_agent
from scoping_agent import ScopingOutput
from utils.clients import get_client

# Import utilities
from utils.web_search import web_search_claude_call

load_dotenv()

# Safety limits
MAX_SEARCHES = 5
MAX_AGENT_TURNS = 10

# Initialize singleton client
structured_client = get_client()


# ============================================================================
# STATE DEFINITION
# ============================================================================

class PlanningState(TypedDict):
    """State for course planning agent"""
    scoping_output: ScopingOutput
    messages: List[Dict]  # Agent conversation with tool calls (raw dicts, not LangChain messages)
    search_count: int  # Track number of searches performed
    turn_count: int  # Track number of agent turns
    course_outline: Optional[CourseOutline]


# ============================================================================
# SYSTEM PROMPT
# ============================================================================

def get_planning_agent_system_prompt(searches_remaining: int) -> str:
    """Generate system prompt with current search limit."""
    return f"""You are an expert course planning agent. Your job is to create a detailed course outline.

You have been provided with scoping information including:
- Topic and user context
- Approved block topics (high-level titles for each learning block)
- User clarifications about their goals

**YOUR TASK:**
Review the information, optionally gather additional targeted research if needed, then generate the detailed course outline.

**AVAILABLE TOOLS:**

1. **web_search**: Search for specific information (LIMIT: {searches_remaining} searches remaining)
   - Use ONLY if there's a specific knowledge gap
   - Be strategic - use for current examples, comparisons, or details not in scoping
   - You have {searches_remaining} searches remaining - use them wisely

2. **generate_outline**: Create the final course outline
   - Call this when you have sufficient information to create a quality outline
   - This generates the complete structured outline with all blocks and sub-blocks
   - Calling this tool completes your task

**GUIDELINES:**

- Only search if there's a clear, specific gap (e.g., competitor comparison, recent examples)
- Be efficient - most topics need 0-2 searches, complex ones might need 3-4
- When ready, call generate_outline - don't delay unnecessarily
- You control the workflow through your tool calls

**IMPORTANT:** You have {searches_remaining} searches remaining. Once exhausted, you must call generate_outline."""


# ============================================================================
# AGENT NODE
# ============================================================================

def agent_node(state: PlanningState) -> PlanningState:
    """
    Main agent node - decides whether to search or generate outline.
    Loops naturally until generate_outline is called or limits exceeded.
    """
    scoping = state["scoping_output"]
    messages = state.get("messages", [])
    search_count = state.get("search_count", 0)
    turn_count = state.get("turn_count", 0)

    # Increment turn count
    turn_count += 1
    state["turn_count"] = turn_count

    # Check if we've exceeded turn limit
    if turn_count > MAX_AGENT_TURNS:
        print(f"\n⚠️ Max agent turns ({MAX_AGENT_TURNS}) exceeded. Forcing outline generation...")
        outline = _generate_outline_internal(state, forced=True)
        state["course_outline"] = outline
        return state

    # On first call, add the initial context
    if not messages:
        # Format context for agent
        clarifications_text = "\n".join([
            f"Q: {c.question}\nA: {c.answer}"
            for c in scoping.user_clarifications
        ]) if scoping.user_clarifications else "None provided"

        block_topics_text = "\n".join([
            f"{i+1}. {topic}"
            for i, topic in enumerate(scoping.block_topics)
        ])

        initial_context = f"""SCOPING OUTPUT:

Topic: {scoping.topic}
User Level: {scoping.current_user_level or 'Not specified'}
Learning Intent: {scoping.intent or 'Not specified'}
Is Technical: {scoping.is_technical}
Number of Blocks Required: {len(scoping.block_topics)}

APPROVED BLOCK TOPICS:
{block_topics_text}

USER CLARIFICATIONS:
{clarifications_text}

SCOPING RESEARCH:
{scoping.research_summary}{(chr(10) + chr(10) + "UPLOADED MATERIAL SUMMARY (use this as authoritative source for sub-block content):" + chr(10) + scoping.ingestion_summary) if scoping.ingestion_summary else ""}

---

Your task: Create a detailed course outline with {len(scoping.block_topics)} blocks.

Review the scoping research above. Decide:
1. Do you need additional targeted searches for specific gaps? If yes, use web_search
2. Are you ready to generate the outline? If yes, use generate_outline

Most topics have comprehensive scoping research. Only search if there's a specific gap."""

        messages = [{"role": "user", "content": initial_context}]

    # Define tools for the agent (OpenAI format for OpenRouter)
    searches_remaining = MAX_SEARCHES - search_count

    tools = [
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": f"Search the web for specific information. You have {searches_remaining} searches remaining. Use only for targeted knowledge gaps not covered in scoping research.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "The search query"
                        },
                        "reasoning": {
                            "type": "string",
                            "description": "Brief explanation of why you need this specific search"
                        }
                    },
                    "required": ["query", "reasoning"]
                }
            }
        },
        {
            "type": "function",
            "function": {
                "name": "generate_outline",
                "description": "Generate the final course outline. Call this when you have sufficient information to create a quality outline.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "reasoning": {
                            "type": "string",
                            "description": "Brief summary of why you're ready to generate (what info you have)"
                        }
                    },
                    "required": ["reasoning"]
                }
            }
        }
    ]

    # Add system message to messages if this is first turn
    if not any(msg.get("role") == "system" for msg in messages):
        messages.insert(0, {"role": "system", "content": get_planning_agent_system_prompt(searches_remaining)})

    # Call OpenRouter (OpenAI-compatible)
    OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json"
    }

    payload = {
        "model": "anthropic/claude-haiku-4.5",
        "messages": messages,
        "tools": tools,
        "max_tokens": 4096,
        "temperature": 0.0
    }

    response = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        json=payload,
        headers=headers
    )
    response.raise_for_status()

    data = response.json()
    choice = data["choices"][0]
    message = choice["message"]

    # Display text content if present
    if message.get("content"):
        print(f"\n[Agent Turn {turn_count}]: {message['content']}")

    # Process tool calls (OpenAI format)
    if message.get("tool_calls"):
        # Add assistant message with tool calls
        messages.append({
            "role": "assistant",
            "content": message.get("content"),
            "tool_calls": message["tool_calls"]
        })

        for tool_call in message["tool_calls"]:
            tool_name = tool_call["function"]["name"]
            tool_input = json.loads(tool_call["function"]["arguments"])
            tool_id = tool_call["id"]

            tool_result_content = None

            if tool_name == "web_search":
                # Check if search limit exceeded
                if search_count >= MAX_SEARCHES:
                    print(f"\n⚠️ Search limit ({MAX_SEARCHES}) reached. Ignoring web_search request.")
                    tool_result_content = f"Search limit ({MAX_SEARCHES}) exceeded. You must call generate_outline now."
                else:
                    print(f"\n[Web Search {search_count + 1}/{MAX_SEARCHES}]")
                    print(f"Query: {tool_input['query']}")
                    print(f"Reasoning: {tool_input['reasoning']}")

                    # Perform search
                    search_response = web_search_claude_call(tool_input['query'])

                    # Extract and truncate search text
                    search_text = ""
                    for block in search_response.content:
                        if block.type == "text":
                            search_text += block.text + "\n"

                    # Truncate to prevent context explosion (keep first 2000 chars)
                    if len(search_text) > 2000:
                        search_text = search_text[:2000] + f"\n\n[... truncated {len(search_text) - 2000} chars]"

                    print(f"Search completed ({len(search_text)} chars)")

                    # Increment search count
                    state["search_count"] = search_count + 1
                    search_count = state["search_count"]

                    tool_result_content = search_text

            elif tool_name == "generate_outline":
                print("\n[Generate Outline]")
                print(f"Agent reasoning: {tool_input['reasoning']}")

                # Generate the outline
                outline = _generate_outline_internal(state, agent_notes=tool_input.get('reasoning'))

                # Store in state - this triggers termination
                state["course_outline"] = outline

                tool_result_content = f"✅ Outline generated successfully: {len(outline.learning_blocks)} blocks"

            # Add tool result to messages (OpenAI format)
            messages.append({
                "role": "tool",
                "tool_call_id": tool_id,
                "content": tool_result_content
            })
    else:
        # No tool calls - just text response
        messages.append({
            "role": "assistant",
            "content": message.get("content", "")
        })

    # Update state
    state["messages"] = messages

    return state


def _generate_outline_internal(state: PlanningState, forced: bool = False, agent_notes: Optional[str] = None) -> CourseOutline:
    """
    Internal function to generate the outline using COURSE_OUTLINE_PROMPT.
    Extracts additional research from agent conversation.

    Args:
        state: Current planning state
        forced: Whether this generation was forced due to limits
        agent_notes: Optional notes from agent about why it's ready to generate
    """
    scoping = state["scoping_output"]
    messages = state.get("messages", [])

    # Extract any additional research from the conversation
    additional_research_parts = []
    for msg in messages:
        if msg["role"] == "user" and isinstance(msg["content"], list):
            for content in msg["content"]:
                if isinstance(content, dict) and content.get("type") == "tool_result":
                    # This is a search result
                    result_text = content.get("content", "")
                    # Skip the search limit messages
                    if "Search limit" not in result_text and "Outline generated" not in result_text:
                        additional_research_parts.append(result_text)

    additional_research = "\n\n".join(additional_research_parts) if additional_research_parts else "No additional research performed"

    # Add agent notes if provided
    if agent_notes:
        additional_research = f"Agent's reasoning for generation: {agent_notes}\n\n{additional_research}"

    if forced:
        additional_research = f"[Note: Generation forced due to iteration limits]\n\n{additional_research}"

    # Format user clarifications
    clarifications_text = "\n".join([
        f"Q: {c.question}\nA: {c.answer}"
        for c in scoping.user_clarifications
    ]) if scoping.user_clarifications else "None provided"

    # Format block topics
    block_topics_text = "\n".join([
        f"{i+1}. {topic}"
        for i, topic in enumerate(scoping.block_topics)
    ])

    # Build outline prompt
    outline_prompt = COURSE_OUTLINE_PROMPT.format(
        topic=scoping.topic,
        current_user_level=scoping.current_user_level or "Not specified (assume beginner)",
        intent=scoping.intent or "Not specified",
        is_technical=scoping.is_technical,
        num_blocks=len(scoping.block_topics),
        block_topics=block_topics_text,
        user_clarifications=clarifications_text,
        research_summary=scoping.research_summary,
        additional_research=additional_research
    )

    # Generate outline using structured output
    outline_messages = [{"role": "user", "content": outline_prompt}]
    outline = structured_client.call_structured(outline_messages, CourseOutline)

    # Validate block count matches expected
    num_blocks = len(scoping.block_topics)
    if len(outline.learning_blocks) != num_blocks:
        print(f"\n⚠️ Block count mismatch: Generated {len(outline.learning_blocks)} blocks, expected {num_blocks}")
        print(f"Expected topics: {scoping.block_topics}")

        # For now, accept but warn - could add retry logic here
        if len(outline.learning_blocks) > num_blocks:
            print("Warning: Outline has MORE blocks than approved scope")
        else:
            print("Warning: Outline has FEWER blocks than approved scope")

    # Validate schema
    for i, block in enumerate(outline.learning_blocks, 1):
        if not hasattr(block, 'sub_blocks'):
            raise ValueError(f"Block {i} missing 'sub_blocks' field")
        if not isinstance(block.sub_blocks, list):
            raise ValueError(f"Block {i} 'sub_blocks' must be a list")

    print(f"\n✅ Outline generated: {len(outline.learning_blocks)} blocks")
    print(f"Title: {outline.title}")

    return outline


# ============================================================================
# ROUTING
# ============================================================================

def should_continue(state: PlanningState) -> str:
    """
    Simple routing: if outline exists, we're done. Otherwise, loop back to agent.
    The agent controls when to stop by calling generate_outline.
    """
    if state.get("course_outline"):
        return "end"

    # Safety: also end if we've hit turn limit
    if state.get("turn_count", 0) >= MAX_AGENT_TURNS:
        return "end"

    return "continue"


# ============================================================================
# LANGGRAPH WORKFLOW
# ============================================================================

def create_planning_graph():
    """
    Simple agent loop:
    - agent: Calls tools (web_search, generate_outline) until outline is generated
    - Routing: Continue if no outline, end if outline exists or limits exceeded
    """
    workflow = StateGraph(PlanningState)

    # Single agent node
    workflow.add_node("agent", agent_node)

    # Flow
    workflow.add_edge(START, "agent")

    # Conditional: continue agent loop or end when outline is generated
    workflow.add_conditional_edges(
        "agent",
        should_continue,
        {
            "continue": "agent",  # Loop back - agent will decide next action
            "end": END            # Outline generated or limits hit - we're done
        }
    )

    return workflow.compile(checkpointer=MemorySaver())


# ============================================================================
# API FUNCTION
# ============================================================================

def generate_course_outline(scoping_output: ScopingOutput) -> CourseOutline:
    """
    Generate course outline from scoping output.

    Args:
        scoping_output: Complete scoping output with all context

    Returns:
        CourseOutline with learning blocks
    """
    print("\n" + "="*80)
    print(" COURSE PLANNING AGENT")
    print("="*80)
    print(f"Topic: {scoping_output.topic}")
    print(f"Number of Blocks: {len(scoping_output.block_topics)}")
    print(f"Safety Limits: Max {MAX_SEARCHES} searches, Max {MAX_AGENT_TURNS} turns")
    print("Block Topics:")
    for i, topic in enumerate(scoping_output.block_topics, 1):
        print(f"  {i}. {topic}")
    print("="*80)

    graph = create_planning_graph()
    thread_id = str(uuid.uuid4())

    initial_state = {
        "scoping_output": scoping_output,
        "messages": [],
        "search_count": 0,
        "turn_count": 0,
        "course_outline": None
    }

    config = {"configurable": {"thread_id": thread_id}}

    # Run the agent - it will loop until generate_outline is called or limits hit
    final_state = graph.invoke(initial_state, config)

    if not final_state.get("course_outline"):
        raise RuntimeError("Agent failed to generate course outline")

    outline = final_state["course_outline"]

    print("\n" + "="*80)
    print(" OUTLINE GENERATED")
    print("="*80)
    print(f"Title: {outline.title}")
    print(f"Total Blocks: {len(outline.learning_blocks)}")
    print(f"Searches Used: {final_state.get('search_count', 0)}/{MAX_SEARCHES}")
    print(f"Agent Turns: {final_state.get('turn_count', 0)}/{MAX_AGENT_TURNS}")
    print("\nBlocks:")
    for i, block in enumerate(outline.learning_blocks, 1):
        sub_block_count = len(block.sub_blocks) if hasattr(block, 'sub_blocks') else 0
        print(f"  {i}. {block.title} ({sub_block_count} sub-blocks)")
    print("="*80 + "\n")

    return outline
