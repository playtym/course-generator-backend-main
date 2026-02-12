"""
AI image generation using Google Gemini via OpenRouter.

Generates custom diagrams and illustrations when photo search fails.
Uploads generated images to Cloudinary for storage.
"""

import asyncio
import logging
import os
from datetime import datetime
from typing import Optional

import cloudinary
import cloudinary.uploader
import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"

# Model for image generation - Google Gemini 3 Pro Image Preview
IMAGE_GENERATION_MODEL = "google/gemini-3-pro-image-preview"

# Configure Cloudinary
cloudinary.config(
    cloud_name=os.getenv("CLOUDINARY_CLOUD_NAME"),
    api_key=os.getenv("CLOUDINARY_API_KEY"),
    api_secret=os.getenv("CLOUDINARY_API_SECRET"),
    secure=True
)

# Singleton session with connection pooling
_requests_session_singleton = None


def _get_requests_session():
    """Get singleton requests session with connection pooling."""
    global _requests_session_singleton
    if _requests_session_singleton is None:
        _requests_session_singleton = requests.Session()
    return _requests_session_singleton


def create_image_prompt(concept: str, context: str) -> str:
    """
    Create a detailed image generation prompt from concept and context.
    
    Args:
        concept: What to visualize
        context: Additional context
        
    Returns:
        Detailed prompt for image generation
    """
    base_prompt = f"Create a clear, educational diagram illustrating: {concept}"
    
    if context:
        base_prompt += f". {context}"
    
    # Add style guidelines for educational diagrams
    style_guidelines = """

Style requirements:
- Clean, minimalist design suitable for educational content
- Clear labels and annotations
- Professional diagram style
- High contrast for readability
- Focus on clarity and pedagogical value
- Avoid decorative elements"""
    
    return base_prompt + style_guidelines


def _sync_cloudinary_upload(base64_data: str, public_id: str) -> Optional[dict]:
    """Synchronous Cloudinary upload - to be called via asyncio.to_thread()."""
    return cloudinary.uploader.upload(
        f"data:image/png;base64,{base64_data}",
        public_id=public_id,
        resource_type="image",
        folder="course_visuals/ai_generated"
    )


async def upload_base64_to_cloudinary(
    base64_data: str,
    concept: str
) -> Optional[str]:
    """
    Upload base64 image data to Cloudinary.
    
    Args:
        base64_data: Base64 encoded image data
        concept: Concept name for organizing in Cloudinary
        
    Returns:
        Cloudinary URL, or None if upload fails
    """
    try:
        # Generate unique public_id
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        safe_concept = "".join(c if c.isalnum() else "_" for c in concept[:50])
        public_id = f"course_visuals/ai_generated/{safe_concept}_{timestamp}"
        
        # Upload to Cloudinary - use asyncio.to_thread to avoid blocking
        logger.info(f"Uploading AI-generated image to Cloudinary: {public_id}")
        
        upload_result = await asyncio.to_thread(
            _sync_cloudinary_upload,
            base64_data,
            public_id
        )
        
        url = upload_result.get("secure_url")
        
        if url:
            logger.info(f"Successfully uploaded to Cloudinary: {url}")
            return url
        else:
            logger.error("Cloudinary upload succeeded but no URL returned")
            return None
            
    except Exception as e:
        logger.error(f"Failed to upload to Cloudinary: {e}", exc_info=True)
        return None


def _sync_openrouter_request(session, url: str, json: dict, headers: dict, timeout: int) -> requests.Response:
    """Synchronous OpenRouter request - to be called via asyncio.to_thread()."""
    response = session.post(url, json=json, headers=headers, timeout=timeout)
    response.raise_for_status()
    return response


async def generate_image_openrouter(
    concept: str,
    context: str = ""
) -> Optional[str]:
    """
    Generate custom diagram using OpenRouter (Google Gemini 3 Pro Image).
    
    This is called only after photo search fails, as it's more expensive.
    
    Args:
        concept: What to visualize
        context: Additional context
        
    Returns:
        Cloudinary URL of generated image, or None if generation fails
    """
    if not OPENROUTER_API_KEY:
        logger.error("OPENROUTER_API_KEY not configured")
        return None
        
    try:
        # Create detailed image prompt
        prompt = create_image_prompt(concept, context)
        
        logger.info(f"Generating AI diagram with OpenRouter: {concept}")
        logger.debug(f"Image prompt: {prompt}")
        
        # Call OpenRouter API for image generation
        headers = {
            "Authorization": f"Bearer {OPENROUTER_API_KEY}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://course-generator.app",  # Optional
            "X-Title": "Course Generator"  # Optional
        }
        
        payload = {
            "model": IMAGE_GENERATION_MODEL,
            "messages": [
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            "modalities": ["image", "text"]  # Required for image generation
        }
        
        session = _get_requests_session()
        
        # Use asyncio.to_thread to avoid blocking the event loop
        response = await asyncio.to_thread(
            _sync_openrouter_request,
            session,
            OPENROUTER_API_URL,
            payload,
            headers,
            60  # timeout
        )
        
        data = response.json()
        
        # Extract image data from response per OpenRouter documentation
        # Images are in message["images"] field, not in content
        if "choices" in data and len(data["choices"]) > 0:
            message = data["choices"][0].get("message", {})
            
            # Check for images field (correct format per OpenRouter docs)
            if "images" in message and len(message["images"]) > 0:
                # Get the first image
                image_data = message["images"][0]
                image_url = image_data.get("image_url", {}).get("url", "")
                
                if image_url:
                    # Extract base64 data from data URL (any image format)
                    if image_url.startswith("data:image/") and ";base64," in image_url:
                        # Generic extraction - works for any format (png, jpeg, webp, etc.)
                        base64_data = image_url.split(";base64,")[1]
                        
                        # Upload to Cloudinary
                        logger.info("Received base64 image from OpenRouter, uploading to Cloudinary")
                        url = await upload_base64_to_cloudinary(base64_data, concept)
                        return url
                    elif image_url.startswith("http"):
                        # Direct URL (less common)
                        logger.info(f"Received image URL from OpenRouter: {image_url}")
                        return image_url
                    else:
                        logger.error(f"Unexpected image URL format: {image_url[:100]}")
                        return None
                else:
                    logger.error("No URL in image data")
                    return None
            else:
                # Model might not support image generation, or returned text instead
                content = message.get("content", "")
                logger.warning("No images field in response. Model may not support image generation.")
                logger.debug(f"Response content (first 200 chars): {content[:200]}")
                return None
        else:
            logger.error(f"No choices in OpenRouter response: {data}")
            return None
            
    except requests.exceptions.RequestException as e:
        logger.error(f"OpenRouter API request failed: {e}", exc_info=True)
        return None
    except Exception as e:
        logger.error(f"AI image generation failed: {e}", exc_info=True)
        return None
