"""Web search utilities using Claude's web_search tool."""

import asyncio
import os
from pathlib import Path

import anthropic
from dotenv import load_dotenv

load_dotenv()

# Create logging directories
LOGS_DIR = Path("search_logs")
INITIAL_SEARCH_DIR = LOGS_DIR / "initial_search"
AGENT_SEARCH_DIR = LOGS_DIR / "agent_search"

# Create directories if they don't exist
INITIAL_SEARCH_DIR.mkdir(parents=True, exist_ok=True)
AGENT_SEARCH_DIR.mkdir(parents=True, exist_ok=True)

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")

# Singleton Anthropic client for web search
_anthropic_client_singleton = None


def _get_anthropic_client():
    """Get singleton Anthropic client for web search."""
    global _anthropic_client_singleton
    if _anthropic_client_singleton is None:
        _anthropic_client_singleton = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    return _anthropic_client_singleton


def _sync_web_search(prompt: str):
    """Synchronous web search call - to be called via asyncio.to_thread() or directly."""
    client = _get_anthropic_client()
    response = client.messages.create(
        model="claude-haiku-4-5",
        max_tokens=4096,
        messages=[{"role": "user", "content": prompt}],
        tools=[{
            "type": "web_search_20250305",
            "name": "web_search",
            "max_uses": 5
        }]
    )
    return response


def web_search_claude_call(prompt: str):
    """
    Perform web search using Claude's web_search tool (synchronous).
    This is independent of the structured output client choice.
    
    Note: This function is synchronous and should be wrapped with 
    asyncio.to_thread() when called from async context.

    Args:
        prompt: The search query or prompt

    Returns:
        Anthropic API response with web search results
    """
    return _sync_web_search(prompt)


async def web_search_claude_call_async(prompt: str):
    """
    Perform web search using Claude's web_search tool (async).
    Use this version when calling from async code to avoid blocking.

    Args:
        prompt: The search query or prompt

    Returns:
        Anthropic API response with web search results
    """
    return await asyncio.to_thread(_sync_web_search, prompt)
