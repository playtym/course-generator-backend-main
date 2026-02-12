import pytest
import sys
import os
import json
import time
from unittest.mock import patch, MagicMock
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from tests.llm_logger import LLMLogger
from utils.clients import OpenRouterClient
from scoping_agent import start_scoping, submit_responses, submit_scope_approval, ScopingOutput
from course_planning_agent import generate_course_outline

# Initialize logger
logger = LLMLogger()

# ============================================================================
# MOCK LLM CLIENT
# ============================================================================

ORIGINAL_CALL_LLM = OpenRouterClient.call_llm
ORIGINAL_CALL_STRUCTURED = OpenRouterClient.call_structured

def logged_call_llm(self, messages, model=None, response_format=None):
    start_time = time.time()
    try:
        response = ORIGINAL_CALL_LLM(self, messages, model, response_format)
        duration = (time.time() - start_time) * 1000
        logger.log_call(model or self.default_model, messages, response, duration)
        return response
    except Exception as e:
        logger.log_error(f"LLM Call Failed: {str(e)}")
        raise

def logged_call_structured(self, messages, schema, model=None):
    start_time = time.time()
    try:
        # Log input before call in case it fails
        logger.log_step(f"Preparing Structured Call: {schema.__name__}", f"Model: {model or self.default_model}")
        
        response = ORIGINAL_CALL_STRUCTURED(self, messages, schema, model)
        
        duration = (time.time() - start_time) * 1000
        # Serialize response model to JSON for logging
        response_json = response.model_dump_json(indent=2)
        logger.log_call(model or self.default_model, messages, response_json, duration)
        return response
    except Exception as e:
        logger.log_error(f"Structured LLM Call Failed: {str(e)}")
        raise

# ============================================================================
# TESTS
# ============================================================================

@pytest.fixture(scope="module", autouse=True)
def patch_llm_client():
    """Patch the LLM client to log all calls."""
    with patch.object(OpenRouterClient, 'call_llm', side_effect=logged_call_llm, autospec=True), \
         patch.object(OpenRouterClient, 'call_structured', side_effect=logged_call_structured, autospec=True):
        yield

@pytest.mark.asyncio
async def test_scoping_to_outline_flow():
    """
    End-to-end test of the Scoping -> Course Planning flow.
    Logs all LLM interactions to tests/logs/.
    """
    logger.log_step("STARTING TEST: Scoping -> Course Planning")
    
    # 1. Start Scoping
    logger.log_step("STEP 1: Start Scoping Agent")
    topic = "Introduction to Underwater Basket Weaving"
    user_request = f"I want to learn {topic} for beginners."
    
    # Note: start_scoping is synchronous in the provided code, but LangGraph might be async underneath.
    # The provided code shows synchronous wrapper.
    thread_id, result = start_scoping(
        user_request=user_request,
        time_constraint_minutes=30
    )
    
    assert thread_id is not None
    assert result['status'] in ['in_progress', 'completed']
    
    state = result['state']
    
    # 2. Handle Agent Interactions
    # The agent might return questions (clarification_questions) OR a proposed scope (proposed_scope).
    
    # Simple loop to handle up to 3 turns
    max_turns = 3
    final_scoping_output = None
    
    for i in range(max_turns):
        logger.log_step(f"Interaction Turn {i+1}", f"Current State Keys: {state.keys()}")
        
        # Case A: Scoping Complete
        if state.get("scoping_complete"):
            logger.log_step("Scoping marked as complete by agent")
            final_scoping_output = state.get("scoping_output")
            break
            
        # Case B: Proposed Scope needs approval
        if state.get("proposed_scope"):
            logger.log_step("Agent proposed a scope", str(state["proposed_scope"]))
            
            # For testing purposes, we automatically approve
            logger.log_step("STEP: Approving Scope automatically")
            final_state = submit_scope_approval(thread_id, approved=True)
            
            if final_state.get("scoping_complete"):
                final_scoping_output = final_state.get("scoping_output")
                break
            else:
                state = final_state
                continue

        # Case C: Clarification Questions
        if state.get("clarification_questions"):
            questions = state["clarification_questions"].questions # Access Pydantic model
            logger.log_step("Agent asked clarification questions", str(questions))
            
            # Generate dummy answers
            answers = ["Beginner level", "Just for fun", "No coding"][:len(questions)]
            logger.log_step("STEP: Submitting Answers", str(answers))
            
            final_state = submit_responses(thread_id, answers)
            state = final_state
            continue
            
        # Case D: Validation failure (shouldn't happen with simple prompt)
        if state.get("validation_status") == "rejected":
             logger.log_error(f"Validation Rejected: {state.get('validation_feedback')}")
             pytest.fail("Scoping agent rejected the request")

    # Verify we got a scoping output
    assert final_scoping_output is not None, "Failed to get scoping output after max turns"
    logger.log_step("STEP: Scoping Complete", f"Scoping Output: {final_scoping_output}")
    
    # 3. Course Planning
    logger.log_step("STEP: Generating Course Outline")
    
    # Convert dict to ScopingOutput object if it's a dict (agent might return dict)
    if isinstance(final_scoping_output, dict):
        from scoping_agent import ScopingOutput
        # Handle UserClarification objects if nested
        # Simplified conversion for test
        final_scoping_output = ScopingOutput(**final_scoping_output)
         
    outline = generate_course_outline(final_scoping_output)
    
    assert outline is not None
    assert outline.title is not None
    assert len(outline.learning_blocks) > 0
    
    logger.log_step("SUCCESS: Generated Outline", f"Title: {outline.title}\nModules: {len(outline.learning_blocks)}")
    
    # Log the final outline structure
    logger.log_step("Final Outline Structure", str(outline.model_dump()))

