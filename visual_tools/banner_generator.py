"""
Banner image generation for courses.

Generates wide rectangular banner images for course headers using AI.
"""

import logging
from typing import Optional

from .openrouter_image import generate_image_openrouter

logger = logging.getLogger(__name__)


def create_banner_prompt(course_title: str, topic: str) -> str:
    """
    Create a detailed prompt for banner image generation.

    Args:
        course_title: The course title
        topic: Main topic/subject

    Returns:
        Detailed prompt for banner generation
    """
    base_prompt = f"Create a professional, high-quality educational image about {topic} for a course titled '{course_title}'."

    # Style guidelines optimized for banner imagery
    style_guidelines = """

Style requirements:
- Wide rectangular format (16:9 aspect ratio)
- Professional, modern, visually striking educational imagery
- Rich, vibrant visuals that represent the course topic
- NOT a dark background - create a full, detailed, colorful scene/illustration
- Abstract or realistic style (whichever fits the topic best)
- High quality, detailed, professional look
- Educational and inspiring aesthetic
- Think: high-end course marketplace banner (Udemy, Coursera style)
- Modern illustration or 3D render style
- Bright, engaging, professional color palette
- NO TEXT OR WORDS in the image"""

    return base_prompt + style_guidelines


async def generate_course_banner(
    course_title: str,
    topic: str
) -> Optional[str]:
    """
    Generate a banner image for a course.

    Args:
        course_title: The course title
        topic: Main course topic

    Returns:
        Cloudinary URL of generated banner, or None if generation fails
    """
    try:
        logger.info(f"Generating banner for course: {course_title}")

        # Create banner prompt
        prompt = create_banner_prompt(course_title, topic)

        # Generate using OpenRouter (already uploads to Cloudinary)
        banner_url = await generate_image_openrouter(
            concept=f"course_banner_{topic}",
            context=prompt
        )

        if banner_url:
            logger.info(f"Banner generated successfully: {banner_url}")
            return banner_url
        else:
            logger.warning(f"Banner generation returned no URL for: {course_title}")
            return None

    except Exception as e:
        logger.error(f"Failed to generate banner for {course_title}: {e}", exc_info=True)
        return None
