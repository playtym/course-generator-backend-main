"""Pydantic models for scoping and course planning."""

from typing import Dict, List, Optional

from pydantic import BaseModel, Field

# ============================================================================
# TOPIC EXTRACTION MODELS
# ============================================================================

class ExtractedEntities(BaseModel):
    """Basic information extracted from user request."""
    topic: str = Field(description="Main topic/subject to learn")
    current_user_level: Optional[str] = Field(description="User's current level in terms of understanding the topic")
    time_preference: Optional[str] = Field(description="Time constraint in understanding this topic")
    intent: Optional[str] = Field(description="Learning intent for this topic")
    is_technical: bool = Field(default=False, description="Whether this is a technical/programming course that needs coding exercises")
    additional_context: Dict[str, str] = Field(default={}, description="Any other relevant info")


# ============================================================================
# CLARIFICATION MODELS
# ============================================================================

class ClarificationQuestions(BaseModel):
    """Clarification questions to ask the user."""
    questions: List[str] = Field(description="List of clarification questions")


# ============================================================================
# COURSE STRUCTURE MODELS
# ============================================================================

class LearningBlock(BaseModel):
    """A learning block within a course outline."""
    block_number: int = Field(description="Block number")
    title: str = Field(description="Main title of the learning block")
    preview: str = Field(description="Brief overview (2-3 sentences) of the main concepts and skills covered in this block")
    sub_blocks: List[str] = Field(description="List of sub-block titles for this learning block")


class CourseOutline(BaseModel):
    """Complete course outline with learning blocks."""
    title: str = Field(description="Title of the course")
    learning_blocks: List[LearningBlock] = Field(description="List of learning blocks with sub-blocks")
