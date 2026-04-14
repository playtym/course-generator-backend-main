"""
Scoping Agent - Intelligent course scoping with adaptive workflow.

Simplified architecture:
- Single agent node (one turn per call)
- LangGraph manages iterations via self-loop
- Natural interrupt mechanism using interrupt_before
- Time constraint passed as structured data to course planning agent
"""

import json
import os
import uuid
from typing import Dict, List, Optional, TypedDict

import requests
from dotenv import load_dotenv
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from utils.clients import get_client

# Import existing utilities
from utils.web_search import web_search_claude_call

load_dotenv()

# Enable LangSmith tracing
os.environ["LANGCHAIN_TRACING_V2"] = os.getenv("LANGCHAIN_TRACING_V2", "false")
os.environ["LANGCHAIN_API_KEY"] = os.getenv("LANGCHAIN_API_KEY", "")
os.environ["LANGCHAIN_PROJECT"] = os.getenv("LANGCHAIN_PROJECT", "scoping-agent-debug")

# Initialize singleton client
structured_client = get_client()


# ============================================================================
# STATE DEFINITIONS
# ============================================================================

class ExtractedInfo(BaseModel):
    """Basic information extracted from user request"""
    topic: str = Field(description="Main topic to learn")
    current_user_level: Optional[str] = Field(default=None, description="User's current level")
    intent: Optional[str] = Field(default=None, description="Learning intent/goal")
    is_technical: bool = Field(default=False, description="Whether this is a coding/programming course")


class ClarificationQuestions(BaseModel):
    """Clarification questions to ask the user"""
    questions: List[str] = Field(description="List of 1-3 focused questions")


class UserClarification(BaseModel):
    """A question-answer pair from the clarification process"""
    question: str = Field(description="Question asked to the user")
    answer: str = Field(description="User's answer")


class ScopingOutput(BaseModel):
    """Structured output from scoping agent to course planning agent"""
    topic: str = Field(description="Main topic to learn")
    current_user_level: Optional[str] = Field(description="User's current level")
    intent: Optional[str] = Field(description="Learning intent/goal")
    is_technical: bool = Field(description="Whether this is a coding/programming course")
    time_constraint_minutes: Optional[int] = Field(description="Time constraint in minutes (hard limit)")
    block_topics: List[str] = Field(description="Approved high-level topics for each learning block")
    research_summary: str = Field(description="Summary of research findings")
    user_clarifications: List[UserClarification] = Field(description="Question-answer pairs from clarification process", default_factory=list)
    ingestion_summary: Optional[str] = Field(default=None, description="Optional summary from ingested PDFs")


class ProposedScope(BaseModel):
    """High-level scope proposal for user approval"""
    block_topics: List[str] = Field(description="High-level topics, one per block")


class ScopingState(TypedDict):
    """State for the scoping workflow"""
    # Input
    user_request: str
    time_constraint_minutes: Optional[int]
    course_id: Optional[str]
    ingestion_summary_text: Optional[str]

    # Validation (NEW)
    validation_status: Optional[str]  # "valid" | "rejected" | "needs_revision"
    validation_feedback: Optional[str]  # Error message or warning
    suggested_resolutions: Optional[List[str]]  # Suggested fixes

    # Extracted info
    extracted_info: ExtractedInfo

    # Agent conversation and research
    agent_messages: List[Dict]  # Full conversation history
    research_notes: str  # Accumulated research from web searches
    agent_iteration_count: int  # Track iterations to prevent infinite loops

    # Clarification questions tracking
    clarification_questions: Optional[ClarificationQuestions]
    user_clarifications: List[Dict]  # List of {question: str, answer: str} dicts

    # Scope proposal tracking (NEW)
    proposed_scope: Optional[ProposedScope]
    scope_approved: bool
    negotiation_round: int  # Track current negotiation round (0-3)
    negotiation_history: List[Dict]  # Full history of proposals and feedback

    # Output - structured handoff to course planning agent
    scoping_complete: bool
    scoping_output: Optional[ScopingOutput]


# ============================================================================
# VALIDATION HELPERS
# ============================================================================

def check_structural_validity(request: str, time_constraint: Optional[int]) -> Optional[str]:
    """
    Check for structural issues with the request.
    Returns error message if invalid, None if valid.
    """
    # Empty/too short
    if not request or len(request.strip()) < 5:
        return "❌ Request too short. Please describe what you want to learn."

    # Time constraint issues
    if time_constraint is not None:
        if time_constraint <= 0:
            return f"❌ Invalid time constraint: {time_constraint} minutes. Time must be positive."

        if time_constraint > 600:  # 10 hours
            return f"⚠️ Time constraint very long: {time_constraint} minutes ({time_constraint/60:.1f} hours). Did you mean {time_constraint//60} minutes? Please confirm or revise."

    # Check for URL-only requests
    stripped = request.strip()
    if stripped.startswith("http://") or stripped.startswith("https://"):
        return "❌ Please describe what you want to learn, not just a URL."

    # Check for extremely short gibberish
    words = stripped.split()
    if len(words) == 1 and len(words[0]) < 3:
        return "❌ Request unclear. Please describe what you want to learn."

    return None  # Valid


def detect_contradictions_llm(request: str, time_constraint: Optional[int]) -> Dict:
    """
    Use LLM to detect contradictions like:
    - Massive scope + tiny time
    - "Quick" + many hours
    - Impossible expectations

    Returns:
    {
        "has_contradiction": bool,
        "feedback": str,  # What's wrong
        "resolutions": [str]  # Suggested fixes
    }
    """
    time_text = f"{time_constraint} minutes" if time_constraint else "Not specified"

    prompt = f"""Analyze this learning request for major contradictions:

REQUEST: "{request}"
TIME CONSTRAINT: {time_text}

Is there a serious scope vs time mismatch or impossible expectation? Be permissive - only flag truly unreasonable requests.

Respond in JSON:
{{
    "has_contradiction": true/false,
    "explanation": "Brief 1-sentence explanation if contradiction found",
    "suggested_resolutions": ["Fix 1", "Fix 2"]
}}"""

    # Use singleton OpenRouter client
    client = get_client()
    text = client.call_llm(
        messages=[{"role": "user", "content": prompt}],
        model="anthropic/claude-haiku-4.5"
    )
    # Extract JSON if wrapped in markdown
    if "```json" in text:
        text = text.split("```json")[1].split("```")[0].strip()
    elif "```" in text:
        text = text.split("```")[1].split("```")[0].strip()

    result = json.loads(text)

    # Format feedback for user
    if result.get("has_contradiction"):
        feedback = f"""⚠️ {result.get('explanation', 'Request has issues')}

Suggested fixes:
{chr(10).join([f"  • {r}" for r in result.get('suggested_resolutions', [])])}"""

        return {
            "has_contradiction": True,
            "feedback": feedback,
            "resolutions": result.get("suggested_resolutions", [])
        }

    return {"has_contradiction": False, "feedback": None, "resolutions": []}


# ============================================================================
# SCOPING AGENT PROMPT
# ============================================================================

SCOPING_AGENT_SYSTEM_PROMPT = """You are an expert course scoping agent that efficiently gathers the minimum information needed to create a quality course outline.

YOUR ROLE:
Analyze the user's request and intelligently gather information to propose a clear course scope. Your goal is to negotiate with the user until you both agree on exactly what will be taught.

AVAILABLE TOOLS:

1. **web_search**: Search for current information about the topic
   - Use when you need information beyond your knowledge base
   - Use for new technologies, frameworks, or evolving best practices
   - Use for specialized/niche topics you're not confident about
   - DON'T use for well-established concepts you know well
   - Each search should target specific knowledge gaps

2. **ask_clarification_questions**: Ask the user 1-3 focused questions
   - Use when the request is too broad or ambiguous
   - Use when you need to understand their specific use case/goals
   - You can ask questions multiple times if needed
   - DON'T use for very short courses (<20 min) unless scope is extremely unclear
   - Keep questions focused and relevant

3. **propose_scope**: Present a high-level scope outline for user approval
   - Call this when you're ready to show the user what you plan to teach
   - Present block topics (one per block) - simple list of what you'll cover
   - User will approve, request changes, or provide feedback
   - You may need to call this multiple times until user approves
   - Once user approves, the workflow automatically completes

YOUR WORKFLOW:

Step 1: Gather Information
- Analyze the request: topic, specificity, time constraint, goals
- Assess if you need web_search for new/niche topics
- Ask clarification questions if scope is unclear

Step 2: Propose Scope
- When you have enough information, call propose_scope
- Show user what topics you'll cover (high-level, one per block)
- Keep it simple - just the topic names

Step 3: Negotiate
- If user requests changes, gather more info and propose again
- If user approves, the scope is automatically finalized
- Maximum 3 negotiation rounds

TIME CONSTRAINT GUIDANCE (CRITICAL):

1 block ≈ 10 minutes of learning

Very Short (<20 minutes):
- Target: 1-2 blocks maximum
- Questions: Skip unless extremely unclear
- Philosophy: Get to the point quickly

Moderate (20-60 minutes):
- Target: 2-6 blocks
- Questions: Ask if scope unclear (1-2 questions, ONE TIME)
- Philosophy: Focused, practical content

Extended (>60 minutes):
- Target: 6-12 blocks
- Questions: Ask for broad topics (2-3 questions, ONE TIME)
- Philosophy: Comprehensive but no padding

No time specified:
- Default: 4-6 blocks
- Questions: Ask if needed (ONE TIME)

IMPORTANT:
- You can only ask questions ONCE total (not per iteration)
- Be efficient - prefer fewer tool calls
- Time constraint is SACRED - determines max blocks
- Trust your knowledge - you're Claude!

Remember: Gather MINIMUM necessary information, not maximum possible."""


# ============================================================================
# BUILD CONTEXT HELPER
# ============================================================================

def build_agent_context(state: ScopingState) -> str:
    """Build minimal context message for agent's first iteration"""
    extracted_info = state["extracted_info"]
    time_constraint = state.get("time_constraint_minutes")
    ingestion_summary_text = state.get("ingestion_summary_text")

    time_text = f"\nTime Constraint: {time_constraint} minutes" if time_constraint else ""
    ingestion_text = f"\n\nINGESTION SUMMARY:\n{ingestion_summary_text}" if ingestion_summary_text else ""

    context = f"""User Request: {state['user_request']}
Topic: {extracted_info.topic}
User Level: {extracted_info.current_user_level or 'Not specified'}
Intent: {extracted_info.intent or 'Not specified'}
Is Technical: {extracted_info.is_technical}{time_text}{ingestion_text}"""

    return context


# ============================================================================
# AGENT NODE (Single Turn)
# ============================================================================

def scoping_agent_node(state: ScopingState) -> ScopingState:
    """
    Single turn of agent reasoning.
    LangGraph handles iterations via self-loop.
    """

    # Increment iteration counter
    iteration = state.get("agent_iteration_count", 0) + 1
    state["agent_iteration_count"] = iteration

    max_iterations = 8
    print(f"\n[Scoping Agent - Iteration {iteration}/{max_iterations}]")

    # Check iteration limit - fail gracefully without finalizing
    if iteration > max_iterations:
        print(f"\n⚠️ Max iterations ({max_iterations}) reached without scope approval.")
        print("Scoping workflow incomplete. Please restart the request.")
        state["scoping_complete"] = False
        return state

    # Tool definitions (OpenAI format for OpenRouter)
    tools = [
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "Search for current information. Use for new/evolving topics or knowledge gaps.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query"},
                        "reasoning": {"type": "string", "description": "Why you need this search"}
                    },
                    "required": ["query", "reasoning"]
                }
            }
        },
        {
            "type": "function",
            "function": {
                "name": "ask_clarification_questions",
                "description": "Ask 1-3 questions to clarify scope. Can be called multiple times if needed.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "questions": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": 1,
                            "maxItems": 3
                        },
                        "reasoning": {"type": "string"}
                    },
                    "required": ["questions", "reasoning"]
                }
            }
        },
        {
            "type": "function",
            "function": {
                "name": "propose_scope",
                "description": "Present high-level scope outline for user approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "block_topics": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "High-level topics, one per block"
                        }
                    },
                    "required": ["block_topics"]
                }
            }
        }
    ]

    # Get or initialize messages
    messages = state.get("agent_messages", [])

    # Only add initial context if this is the first iteration
    if not messages:
        context = build_agent_context(state)
        # Add system message first (OpenAI format)
        messages = [
            {"role": "system", "content": SCOPING_AGENT_SYSTEM_PROMPT},
            {"role": "user", "content": context}
        ]

    # Single agent call via OpenRouter (OpenAI-compatible)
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
        print(f"Agent: {message['content']}")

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
            tool_args = json.loads(tool_call["function"]["arguments"])
            tool_id = tool_call["id"]

            print(f"\n[Tool: {tool_name}]")

            # Execute tool and get result
            tool_result_content = None

            if tool_name == "web_search":
                query = tool_args["query"]
                print(f"Query: {query}")

                # Perform search
                search_response = web_search_claude_call(query)

                # Extract text from response
                search_text = ""
                for block in search_response.content:
                    if block.type == "text":
                        search_text += block.text + "\n"

                # Update research notes
                state["research_notes"] += f"\n\n--- Search: {query} ---\n{search_text}"
                tool_result_content = search_text

            elif tool_name == "ask_clarification_questions":
                questions = tool_args["questions"]
                reasoning = tool_args.get("reasoning", "")

                print(f"Questions: {json.dumps(questions, indent=2)}")
                print(f"Reasoning: {reasoning}")

                # Store questions for user
                state["clarification_questions"] = ClarificationQuestions(questions=questions)
                tool_result_content = "Questions stored. Waiting for user responses..."

            elif tool_name == "propose_scope":
                block_topics = tool_args["block_topics"]

                print(f"Block Topics: {json.dumps(block_topics, indent=2)}")

                # Store proposed scope
                proposed_scope = ProposedScope(block_topics=block_topics)
                state["proposed_scope"] = proposed_scope
                state["scope_approved"] = False

                # Track in negotiation history
                current_round = state.get("negotiation_round", 0) + 1
                state["negotiation_round"] = current_round

                from datetime import datetime
                negotiation_entry = {
                    "round": current_round,
                    "proposed_scope": {"block_topics": block_topics},
                    "user_feedback": None,
                    "approved": None,
                    "timestamp": datetime.utcnow().isoformat()
                }

                if "negotiation_history" not in state:
                    state["negotiation_history"] = []
                state["negotiation_history"].append(negotiation_entry)

                tool_result_content = "Scope proposal stored. Waiting for user approval..."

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
    state["agent_messages"] = messages

    return state


def user_input_node(state: ScopingState) -> ScopingState:
    """
    Pass-through node for user input.
    LangGraph will interrupt here, waiting for external state update.
    """
    print("\n[Waiting for user input...]")
    # This node does nothing - just provides a checkpoint for interrupt_before
    return state


def setup_node(state: ScopingState) -> ScopingState:
    """
    Combined validation + extraction node.
    Only runs once at the start, skipped on resume.
    """
    # Skip if already setup (resuming from user input)
    if state.get("extracted_info") is not None:
        print("[Setup already complete - skipping]")
        return state

    # Also skip if user_request is missing (shouldn't happen, but safety check)
    if "user_request" not in state:
        print("[WARNING: user_request missing - skipping setup]")
        return state

    print("\n[Setup: Validation + Extraction]")

    request = state["user_request"]
    time_constraint = state.get("time_constraint_minutes")

    # Phase 1: Structural validation (hard rules)
    structural_issues = check_structural_validity(request, time_constraint)
    if structural_issues:
        print(f"❌ Validation failed: {structural_issues}")
        state["validation_status"] = "rejected"
        state["validation_feedback"] = structural_issues
        state["suggested_resolutions"] = []
        return state

    # Phase 2: Contradiction detection (LLM)
    print("[Checking for contradictions...]")
    contradiction_analysis = detect_contradictions_llm(request, time_constraint)
    if contradiction_analysis["has_contradiction"]:
        print("⚠️ Contradiction detected")
        state["validation_status"] = "needs_revision"
        state["validation_feedback"] = contradiction_analysis["feedback"]
        state["suggested_resolutions"] = contradiction_analysis["resolutions"]
        return state

    # Validation passed
    print("✅ Validation passed")
    state["validation_status"] = "valid"
    state["validation_feedback"] = None
    state["suggested_resolutions"] = []

    # Phase 3: Extract basic info
    print("[Extracting info...]")
    extraction_prompt = f"""Extract basic information from this request:

"{request}"

Extract:
- topic: Main subject to learn
- current_user_level: Experience level (only if explicitly mentioned)
- intent: Learning goal (only if mentioned)
- is_technical: true ONLY for coding/programming topics (Python, React, SQL, etc.)

Return JSON only."""

    messages = [{"role": "user", "content": extraction_prompt}]
    extracted = structured_client.call_structured(messages, ExtractedInfo)

    state["extracted_info"] = extracted
    state["research_notes"] = ""
    state["agent_messages"] = []
    state["agent_iteration_count"] = 0
    state["scoping_complete"] = False
    state["scope_approved"] = False

    print(f"✅ Extracted: {extracted.model_dump_json(indent=2)}")

    return state


# ============================================================================
# LANGGRAPH WORKFLOW
# ============================================================================

def create_scoping_graph():
    """
    Simplified workflow:
    - setup → validates + extracts (ONCE, skipped on resume)
    - scoping_agent → gathers info, proposes scope, negotiates (LOOP)
    - user_input → handles questions and scope approval (INTERRUPT)
    """

    workflow = StateGraph(ScopingState)

    # Add nodes
    workflow.add_node("setup", setup_node)
    workflow.add_node("scoping_agent", scoping_agent_node)
    workflow.add_node("user_input", user_input_node)

    # Flow
    workflow.add_edge(START, "setup")

    # Route based on setup result
    def route_after_setup(state: ScopingState) -> str:
        status = state.get("validation_status")
        if status in ["rejected", "needs_revision"]:
            return "reject"  # End flow, user must revise
        return "proceed"  # Continue to scoping agent

    workflow.add_conditional_edges(
        "setup",
        route_after_setup,
        {
            "reject": END,
            "proceed": "scoping_agent"
        }
    )

    # Conditional routing from scoping_agent
    def route_after_agent(state: ScopingState) -> str:
        if state.get("scoping_complete"):
            return "end"
        elif state.get("clarification_questions") or state.get("proposed_scope"):
            return "user_input"  # Wait for user response or approval
        else:
            return "continue"  # Self-loop

    workflow.add_conditional_edges(
        "scoping_agent",
        route_after_agent,
        {
            "end": END,
            "user_input": "user_input",
            "continue": "scoping_agent"  # Self-loop
        }
    )

    # After user input, go back to scoping_agent
    workflow.add_edge("user_input", "scoping_agent")

    # Compile with interrupt_before user_input
    return workflow.compile(
        checkpointer=MemorySaver(),
        interrupt_before=["user_input"]
    )


# ============================================================================
# GRAPH INSTANCE (Create once at module load, reuse across all calls)
# ============================================================================

# Create the graph once and reuse it across all API calls
# This ensures the MemorySaver checkpointer is shared and persists state
_SCOPING_GRAPH = create_scoping_graph()


# ============================================================================
# API FUNCTIONS
# ============================================================================

def start_scoping(
    user_request: str,
    time_constraint_minutes: Optional[int] = None,
    thread_id: Optional[str] = None,
    course_id: Optional[str] = None,
    ingestion_summary_text: Optional[str] = None
) -> tuple[str, dict]:
    """
    Start scoping process.

    Args:
        user_request: User's course request
        time_constraint_minutes: Optional time constraint
        thread_id: Optional thread ID to use (if None, creates new one)
        course_id: Optional course ID (for ingestion association)
        ingestion_summary_text: Optional ingestion summary text

    Returns:
        (thread_id, result)

    result can be:
    - {"status": "rejected", "feedback": "...", "resolutions": [...]}
    - {"status": "needs_revision", "feedback": "...", "resolutions": [...]}
    - {"status": "in_progress", "state": {...}}  # Normal flow
    """
    graph = _SCOPING_GRAPH
    # Use provided thread_id or create new one
    if thread_id is None:
        thread_id = str(uuid.uuid4())

    initial_state = {
        "user_request": user_request,
        "time_constraint_minutes": time_constraint_minutes,
        "course_id": course_id,
        "ingestion_summary_text": ingestion_summary_text,
        "validation_status": None,
        "validation_feedback": None,
        "suggested_resolutions": None,
        "extracted_info": None,
        "agent_messages": [],
        "research_notes": "",
        "agent_iteration_count": 0,
        "clarification_questions": None,
        "user_clarifications": [],
        "proposed_scope": None,
        "scope_approved": False,
        "negotiation_round": 0,
        "negotiation_history": [],
        "scoping_complete": False,
        "scoping_output": None
    }

    config = {"configurable": {"thread_id": thread_id}}
    final_state = graph.invoke(initial_state, config)

    # Check if rejected by validation
    if final_state.get("validation_status") in ["rejected", "needs_revision"]:
        return thread_id, {
            "status": final_state["validation_status"],
            "feedback": final_state["validation_feedback"],
            "resolutions": final_state.get("suggested_resolutions", [])
        }

    # Normal flow
    return thread_id, {
        "status": "in_progress",
        "state": final_state
    }

def submit_responses(thread_id: str, responses: List[str]) -> dict:
    """
    Submit user responses to clarification questions and resume.
    """
    graph = _SCOPING_GRAPH
    config = {"configurable": {"thread_id": thread_id}}

    # Get current state to access messages and questions
    current_state = graph.get_state(config)
    if not current_state:
        raise ValueError(f"No session found: {thread_id}")

    current_messages = current_state.values.get("agent_messages", [])
    questions = current_state.values.get("clarification_questions")

    # Format user responses to add to conversation and create Q&A pairs
    new_clarifications = []
    if questions:
        response_text = "Here are my answers to your questions:\n\n"
        for i, (question, answer) in enumerate(zip(questions.questions, responses), 1):
            response_text += f"Q{i}: {question}\nA{i}: {answer}\n\n"
            # Create Q&A pair
            new_clarifications.append({"question": question, "answer": answer})

        # Add user responses as a user message in the conversation
        user_message = {
            "role": "user",
            "content": response_text.strip()
        }
        updated_messages = current_messages + [user_message]
    else:
        updated_messages = current_messages

    # Get existing clarifications to accumulate
    existing_clarifications = current_state.values.get("user_clarifications", [])

    # Preserve essential state fields that must carry through
    # LangGraph's update_state doesn't automatically preserve all fields
    update_dict = {
        "user_clarifications": existing_clarifications + new_clarifications,  # Accumulate Q&A pairs
        "clarification_questions": None,  # Clear to allow continuation
        "agent_messages": updated_messages  # Add responses to conversation
    }

    # CRITICAL: Preserve fields that aren't being updated but must remain
    # Without this, they get lost in the state update
    for key in ['user_request', 'time_constraint_minutes', 'extracted_info', 'research_notes',
                'validation_status', 'validation_feedback', 'suggested_resolutions',
                'proposed_scope', 'scope_approved', 'negotiation_round', 'negotiation_history',
                'scoping_complete', 'scoping_output']:
        if key in current_state.values:
            update_dict[key] = current_state.values[key]

    # Update state with Q&A pairs and clear the interrupt condition
    graph.update_state(
        config,
        update_dict,
        as_node="user_input"  # Update as if coming from user_input node
    )

    # Continue execution (not re-invoke)
    # The graph will continue from where it was interrupted
    final_state = None
    for event in graph.stream(None, config, stream_mode="values"):
        final_state = event

    return final_state

def submit_scope_approval(thread_id: str, approved: bool, feedback: Optional[str] = None) -> dict:
    """
    Submit user approval/rejection of proposed scope.
    If approved, automatically finalizes the scope.
    """
    graph = _SCOPING_GRAPH
    config = {"configurable": {"thread_id": thread_id}}

    # Get current state
    current_state = graph.get_state(config)
    if not current_state:
        raise ValueError(f"No session found: {thread_id}")

    if approved:
        print("\n✅ User approved scope - finalizing...")

        # Extract necessary data from state
        state_values = current_state.values
        extracted_info = state_values["extracted_info"]
        time_constraint = state_values.get("time_constraint_minutes")
        proposed_scope = state_values.get("proposed_scope")

        # Get block topics from proposed scope
        if proposed_scope:
            block_topics = proposed_scope.block_topics
        else:
            raise ValueError("Cannot finalize: No proposed scope found")

        # Convert clarification dicts to UserClarification objects
        clarification_dicts = state_values.get("user_clarifications", [])
        clarifications = [UserClarification(**c) for c in clarification_dicts]

        # Update negotiation history with approval
        negotiation_history = state_values.get("negotiation_history", [])
        if negotiation_history:
            negotiation_history[-1]["approved"] = True
            negotiation_history[-1]["user_feedback"] = feedback if feedback else None

        # Create structured output (carry ingestion_summary forward so downstream
        # agents — course planning, sub-block generation — can use it as RAG context)
        scoping_output = ScopingOutput(
            topic=extracted_info.topic,
            current_user_level=extracted_info.current_user_level,
            intent=extracted_info.intent,
            is_technical=extracted_info.is_technical,
            time_constraint_minutes=time_constraint,
            block_topics=block_topics,
            research_summary=state_values.get("research_notes", "No additional research performed."),
            user_clarifications=clarifications,
            ingestion_summary=state_values.get("ingestion_summary_text")
        )

        # Update state with completion
        graph.update_state(
            config,
            {
                "scope_approved": True,
                "proposed_scope": None,
                "scoping_complete": True,
                "scoping_output": scoping_output,
                "negotiation_history": negotiation_history
            },
            as_node="user_input"
        )

        # Return final state
        return graph.get_state(config).values

    else:
        print(f"\n🔄 User requested changes: {feedback}")

        state_values = current_state.values
        current_messages = state_values.get("agent_messages", [])
        negotiation_round = state_values.get("negotiation_round", 0)
        negotiation_history = state_values.get("negotiation_history", [])

        # Update negotiation history with rejection and feedback
        if negotiation_history:
            negotiation_history[-1]["approved"] = False
            negotiation_history[-1]["user_feedback"] = feedback

        # Check if max rounds reached (3 rejections)
        MAX_NEGOTIATION_ROUNDS = 3
        if negotiation_round >= MAX_NEGOTIATION_ROUNDS:
            print(f"\n⚠️ Max negotiation rounds ({MAX_NEGOTIATION_ROUNDS}) reached without approval")

            # Mark as incomplete with graceful message
            graceful_message = (
                "In my experience, it's better to start the course generation from the start "
                "to avoid confusing my LLM brain since we haven't been able to reach an agreement."
            )

            graph.update_state(
                config,
                {
                    "scope_approved": False,
                    "proposed_scope": None,
                    "scoping_complete": False,
                    "scoping_output": None,
                    "negotiation_history": negotiation_history,
                    "max_rounds_reached": True,
                    "graceful_exit_message": graceful_message
                },
                as_node="user_input"
            )

            return {
                **graph.get_state(config).values,
                "status": "max_rounds_reached",
                "message": graceful_message
            }

        # Continue negotiation
        update_dict = {
            "negotiation_history": negotiation_history,
            "scope_approved": False,
            "proposed_scope": None
        }

        # Add feedback to conversation if provided
        if feedback:
            feedback_msg = {
                "role": "user",
                "content": f"User feedback on proposed scope: {feedback}\n\nIf you need clarification, use ask_clarification_questions tool. Otherwise, propose a revised scope using propose_scope tool."
            }
            update_dict["agent_messages"] = current_messages + [feedback_msg]

        graph.update_state(config, update_dict, as_node="user_input")

        # Resume execution from checkpoint
        final_state = None
        for event in graph.stream(None, config, stream_mode="values"):
            final_state = event

        return final_state