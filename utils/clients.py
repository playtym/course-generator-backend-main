"""
OpenRouter LLM client implementation with singleton pattern.
Provides unified interface for structured and unstructured outputs.

NOTE: Claude is NOT used for content generation anymore.
      Only used for web_search via utils/web_search.py
"""

import json
import os
import re
from typing import Dict, List, Optional

import requests
from dotenv import load_dotenv
from pydantic import BaseModel

load_dotenv()


class OpenRouterClient:
    """Client for OpenRouter API with structured output support."""

    def __init__(self, api_key: str, default_model: str = "anthropic/claude-haiku-4.5"):
        self.api_key = api_key
        self.default_model = default_model
        self.base_url = "https://openrouter.ai/api/v1/chat/completions"

    def call_llm(self, messages: List[Dict[str, str]], model: Optional[str] = None, response_format: Optional[Dict] = None) -> str:
        """
        Make direct API call to OpenRouter with optional model override.

        Args:
            messages: List of message dicts with role and content
            model: Model to use. If None, uses default_model.
            response_format: Optional response format configuration
        """
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": model or self.default_model,
            "messages": messages,
            "temperature": 0.0,
        }

        if response_format:
            payload["response_format"] = response_format

        response = requests.post(self.base_url, headers=headers, json=payload)
        if response.status_code != 200:
            print(f"[ERROR] OpenRouter API error: {response.status_code}")
            print(f"[ERROR] Response: {response.text}")
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]

    def _enforce_strict_schema(self, schema_dict: Dict) -> Dict:
        """
        Recursively set additionalProperties=False to satisfy strict schema requirements.
        """
        if isinstance(schema_dict, dict):
            if schema_dict.get("type") == "object":
                schema_dict["additionalProperties"] = False
            
            for key, value in schema_dict.items():
                if isinstance(value, dict):
                    self._enforce_strict_schema(value)
                elif isinstance(value, list):
                    for item in value:
                        if isinstance(item, dict):
                            self._enforce_strict_schema(item)
        return schema_dict

    def call_structured(self, messages: List[Dict[str, str]], schema: BaseModel, model: Optional[str] = None) -> BaseModel:
        """
        Call LLM with structured output using OpenRouter's native response_format JSON schema support.

        Args:
            messages: List of message dicts with role and content
            schema: Pydantic model to validate response against
            model: Model to use. If None, uses default_model.
        """
        json_schema = schema.model_json_schema()
        # Enforce strict schema compliance
        json_schema = self._enforce_strict_schema(json_schema)

        payload = {
            "model": model or self.default_model,
            "messages": messages,
            "temperature": 0.0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__.lower(),
                    "strict": True,
                    "schema": json_schema,
                }
            }
        }

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        response = requests.post(self.base_url, headers=headers, json=payload)
        
        if response.status_code != 200:
            print(f"[ERROR] OpenRouter API error: {response.status_code}")
            print(f"[ERROR] Response: {response.text}")
            
        response.raise_for_status()

        response_text = response.json()["choices"][0]["message"]["content"]
        response_text = response_text.replace('```json', '').replace('```', '').strip()

        try:
            response_data = json.loads(response_text)
            return schema(**response_data)
        except (json.JSONDecodeError, TypeError) as e:
            json_match = re.search(r"\{.*\}", response_text, re.DOTALL)
            if json_match:
                response_data = json.loads(json_match.group())
                return schema(**response_data)
            raise ValueError(f"Could not parse structured response: {e}")


# ============================================================================
# SINGLETON CLIENT - Initialize once, reuse everywhere
# ============================================================================

_openrouter_client_singleton = None


def get_client() -> OpenRouterClient:
    """
    Get singleton OpenRouter client instance.
    Initializes on first call, returns same instance on subsequent calls.

    This is the primary client for ALL content generation.
    (Claude is only used separately for web_search in utils/web_search.py)

    Returns:
        OpenRouterClient singleton instance

    Raises:
        ValueError: If OPENROUTER_API_KEY not found in environment
    """
    global _openrouter_client_singleton
    if _openrouter_client_singleton is None:
        api_key = os.getenv("OPENROUTER_API_KEY")
        model = os.getenv("OPENROUTER_MODEL", "anthropic/claude-haiku-4.5")
        if not api_key:
            raise ValueError("OPENROUTER_API_KEY not found in environment")
        _openrouter_client_singleton = OpenRouterClient(api_key=api_key, default_model=model)
    return _openrouter_client_singleton


# Alias for backward compatibility during migration
def create_client(*args, **kwargs) -> OpenRouterClient:
    """
    DEPRECATED: Use get_client() instead.
    All arguments are ignored - returns singleton OpenRouter client.
    """
    return get_client()
# Trigger redeploy
