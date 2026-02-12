"""
Image search using Serper.dev API.

Provides real-world image search for concrete concepts and examples.
"""

import asyncio
import logging
import os
from typing import Optional

import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

SERPER_API_KEY = os.getenv("SERPER_API_KEY")
SERPER_API_URL = "https://google.serper.dev/images"

# Singleton session with connection pooling
_requests_session_singleton = None


def _get_requests_session():
    """Get singleton requests session with connection pooling."""
    global _requests_session_singleton
    if _requests_session_singleton is None:
        _requests_session_singleton = requests.Session()
    return _requests_session_singleton


def _sync_serper_request(session, url: str, json: dict, headers: dict, timeout: int) -> requests.Response:
    """Synchronous Serper request - to be called via asyncio.to_thread()."""
    response = session.post(url, json=json, headers=headers, timeout=timeout)
    response.raise_for_status()
    return response


async def search_image_serper(concept: str, context: str = "") -> Optional[str]:
    """
    Search for images using Serper.dev and return the first high-quality result.
    
    This performs due diligence by attempting photo search before expensive AI generation.
    Returns the first suitable image URL, or None if no good matches found.

    
    Args:
        concept: What to search for (e.g., "water filtration plant")
        context: Additional search context (e.g., "industrial treatment")
        
    Returns:
        URL of the best matching image, or None if no suitable images found
    """
    if not SERPER_API_KEY:
        logger.error("SERPER_API_KEY not configured")
        return None
        
    try:
        # Build search query
        query = f"{concept} {context}".strip()
        
        # Call Serper API
        headers = {
            "X-API-KEY": SERPER_API_KEY,
            "Content-Type": "application/json"
        }
        
        payload = {
            "q": query,
            "num": 5  # Get top 5 results for quality
        }
        
        logger.info(f"Searching Serper for: {query}")
        session = _get_requests_session()
        
        # Use asyncio.to_thread to avoid blocking the event loop
        response = await asyncio.to_thread(
            _sync_serper_request,
            session,
            SERPER_API_URL,
            payload,
            headers,
            10  # timeout
        )
        
        data = response.json()
        images = data.get("images", [])
        
        if not images:
            logger.info(f"No images found for: {query}")
            return None
        
        # Return the first result (Serper ranks by relevance)
        # In the future, could add quality filtering here
        best_image = images[0]
        image_url = best_image.get("imageUrl")
        
        if image_url:
            logger.info(f"Found image for '{query}': {image_url[:100]}...")
            return image_url
        else:
            logger.warning(f"Image result has no URL: {best_image}")
            return None
            
    except requests.exceptions.RequestException as e:
        logger.error(f"Serper API request failed: {e}", exc_info=True)
        return None
    except Exception as e:
        logger.error(f"Image search failed: {e}", exc_info=True)
        return None
