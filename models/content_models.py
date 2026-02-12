"""
Data models for content generation phase.

This module defines the data structures used for:
- Module Planning Agent state
- Generated sub-block content
- Quiz questions and answers
- Coding exercises
- Complete block content packages
- Full course content
"""

from typing import Any, Dict, List, Literal, Optional, TypedDict

from pydantic import BaseModel, Field, validator

# ============================================================================
# AGENT STATE (TypedDict for LangGraph)
# ============================================================================

class ModuleState(TypedDict):
    """
    State for Module Planning React Agent.
    Used by LangGraph to track agent execution for a single learning block.
    """
    # Input (provided when agent starts)
    block_number: int                          # Which block this is (1-N)
    block_title: str                           # Title of the learning block
    sub_block_titles: List[str]                # List of sub-block titles from outline
    course_context: Dict[str, Any]             # User context (topic, level, intent, responses)
    course_id: str                             # Parent course identifier

    # Agent conversation (LangGraph message history)
    messages: List[Dict[str, Any]]             # Message history for agent loop

    # Accumulated results (updated by tools)
    completed_sub_blocks: List[Dict[str, Any]] # List of generated sub-block contents
    search_count: int                          # Number of web searches performed
    current_iteration: int                     # Current iteration number

    # Output
    quiz: Optional[Dict[str, Any]]             # Generated quiz (if completed)
    generation_status: str                     # "generating" | "completed" | "error"
    error_message: Optional[str]               # Error message if generation failed
    current_agent_action: str                  # Real-time action for polling


# ============================================================================
# CONTENT MODELS (Pydantic for validation and storage)
# ============================================================================

class SubBlockContent(BaseModel):
    """
    Generated content for one sub-block.

    Content is markdown with code examples, explanations, and practical examples.
    Length is variable based on complexity (guideline: 300-500 words).
    """
    sub_block_number: int = Field(description="Sub-block number within the block (1-based)")
    title: str = Field(description="Title of the sub-block")
    content: str = Field(description="Markdown content with code examples")
    generation_timestamp: Optional[str] = Field(
        default=None,
        description="ISO timestamp when this sub-block was generated"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "sub_block_number": 1,
                "title": "What is useState?",
                "content": "# What is useState?\n\nuseState is a React Hook...",
                "generation_timestamp": "2025-10-14T10:30:00Z"
            }
        }


class QuizQuestion(BaseModel):
    """
    Single multiple-choice quiz question.

    Questions should test understanding with scenario-based problems,
    not just memorization.
    """
    question: str = Field(description="The question text")
    options: List[str] = Field(
        description="Four options (A, B, C, D)",
        min_length=4,
        max_length=4
    )
    correct_answer_index: int = Field(
        description="Index of correct answer (0-3)",
        ge=0,
        le=3
    )
    explanation: str = Field(description="Explanation of why this answer is correct")

    class Config:
        json_schema_extra = {
            "example": {
                "question": "What does useState return?",
                "options": [
                    "A single value",
                    "An array with [value, setter]",
                    "An object with {value, setValue}",
                    "A function"
                ],
                "correct_answer_index": 1,
                "explanation": "useState returns an array with two elements: the current state value and a function to update it."
            }
        }


class BlockQuiz(BaseModel):
    """
    Quiz for a learning block.
    Contains 1-3 multiple-choice questions for quick validation.
    """
    questions: List[QuizQuestion] = Field(
        description="1-3 quiz questions",
        min_length=1,
        max_length=3
    )

    class Config:
        json_schema_extra = {
            "example": {
                "questions": [
                    {
                        "question": "When should you use useState?",
                        "options": [
                            "For all variables in a component",
                            "Only for data that changes over time",
                            "For API calls",
                            "For styling"
                        ],
                        "correct_answer_index": 1,
                        "explanation": "useState is for managing state that changes over time and triggers re-renders."
                    }
                ]
            }
        }


class CodingExercise(BaseModel):
    """
    Coding exercise for a learning block (MVP version).
    Generated on-demand when user requests it for technical courses.
    """
    block_number: int = Field(description="Block number this exercise belongs to")
    problem_description: str = Field(description="Detailed problem description in markdown")
    starter_code: Optional[str] = Field(
        default=None,
        description="Optional starter/template code for the student"
    )
    language: str = Field(
        description="Programming language for the exercise (e.g., 'python', 'javascript', 'java', 'cpp', 'go', 'rust', 'typescript')"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "block_number": 1,
                "problem_description": "# Counter Component\n\nCreate a React component that displays a count and has two buttons to increment and decrement the count using the useState hook.\n\n## Requirements\n- Initialize count to 0\n- Add 'Increment' and 'Decrement' buttons\n- Display the current count",
                "starter_code": "import React from 'react';\n\nfunction Counter() {\n  // Your code here\n  return (\n    <div>\n    </div>\n  );\n}\n\nexport default Counter;"
            }
        }


class CodeSubmission(BaseModel):
    """
    Student's code submission for evaluation.
    """
    code: str = Field(description="Student's submitted code")
    block_number: int = Field(description="Block number of the exercise")
    course_id: str = Field(description="Course ID")


class CodeEvaluation(BaseModel):
    """
    Evaluation results from LLM for submitted code.
    Provides focused, conceptual guidance rather than granular feedback.
    """
    is_correct: bool = Field(description="Whether the solution is correct")
    guidance: str = Field(description="High-level conceptual guidance in markdown format")

    class Config:
        json_schema_extra = {
            "example": {
                "is_correct": False,
                "guidance": "You need to declare two state variables using the `useState` hook - one for the count and one for visibility. Implement the toggle using the functional update pattern to flip the boolean. Use conditional rendering to show/hide the counter controls."
            }
        }


# ============================================================================
# CONTENT EDITING MODELS
# ============================================================================

class EditSubBlockRequest(BaseModel):
    """
    Request to edit sub-block content manually or via AI prompt.
    """
    edit_type: Literal["manual", "prompt"] = Field(
        description="Type of edit: manual (direct markdown) or prompt (AI-assisted)"
    )
    content: Optional[str] = Field(
        default=None,
        description="Updated markdown content (required for manual edits)"
    )
    prompt: Optional[str] = Field(
        default=None,
        description="Editing instructions for LLM (required for prompt-based edits)"
    )

    @validator('content')
    def validate_manual_edit(cls, v, values):
        if values.get('edit_type') == 'manual' and not v:
            raise ValueError("content is required for manual edits")
        return v

    @validator('prompt')
    def validate_prompt_edit(cls, v, values):
        if values.get('edit_type') == 'prompt' and not v:
            raise ValueError("prompt is required for prompt-based edits")
        return v

    class Config:
        json_schema_extra = {
            "example": {
                "edit_type": "manual",
                "content": "# Updated Content\n\nThis is the new markdown content..."
            }
        }


class SubBlockAttachment(BaseModel):
    """
    Metadata for an uploaded attachment (image/video/audio).
    """
    id: str = Field(description="UUID for the attachment")
    filename: str = Field(description="Stored filename (UUID-based)")
    original_filename: str = Field(description="User's original filename")
    file_type: Literal["image", "video", "audio"] = Field(
        description="Type of attachment"
    )
    storage_path: str = Field(description="Relative path in uploads/ directory")
    storage_url: str = Field(description="Full URL for embedding in markdown")
    mime_type: str = Field(description="MIME type of the file")
    size_bytes: int = Field(description="File size in bytes")
    uploaded_at: str = Field(description="ISO timestamp when uploaded")

    # Optional image metadata
    width: Optional[int] = Field(default=None, description="Image width in pixels")
    height: Optional[int] = Field(default=None, description="Image height in pixels")

    class Config:
        json_schema_extra = {
            "example": {
                "id": "550e8400-e29b-41d4-a716-446655440000",
                "filename": "abc123.png",
                "original_filename": "diagram.png",
                "file_type": "image",
                "storage_path": "course-123/block_1/sub_0/abc123.png",
                "storage_url": "/uploads/course-123/block_1/sub_0/abc123.png",
                "mime_type": "image/png",
                "size_bytes": 102400,
                "uploaded_at": "2025-11-23T10:30:00Z",
                "width": 800,
                "height": 600
            }
        }


class AttachmentUploadResponse(BaseModel):
    """
    Response after successful file upload.
    """
    success: bool = Field(default=True)
    attachment: SubBlockAttachment = Field(description="Uploaded attachment metadata")
    markdown_snippet: str = Field(
        description="Ready-to-paste markdown snippet for embedding"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "attachment": {
                    "id": "550e8400-e29b-41d4-a716-446655440000",
                    "filename": "abc123.png",
                    "original_filename": "diagram.png",
                    "file_type": "image",
                    "storage_url": "/uploads/course-123/block_1/sub_0/abc123.png",
                    "mime_type": "image/png",
                    "size_bytes": 102400,
                    "uploaded_at": "2025-11-23T10:30:00Z"
                },
                "markdown_snippet": "![diagram.png](/uploads/course-123/block_1/sub_0/abc123.png)"
            }
        }


class BlockContent(BaseModel):
    """
    Complete content package for one learning block.

    This is what gets stored and returned to the frontend.
    Includes all sub-blocks, quiz, and generation metadata.
    """
    block_number: int = Field(description="Block number in the course (1-based)")
    block_title: str = Field(description="Title of the learning block")
    sub_blocks: List[SubBlockContent] = Field(description="List of generated sub-blocks")
    quiz: BlockQuiz = Field(description="Quiz for this block")
    generation_status: str = Field(
        description="Status of generation",
        pattern="^(pending|generating|completed|error)$"
    )
    error_message: Optional[str] = Field(
        default=None,
        description="Error message if generation failed"
    )
    generation_started_at: Optional[str] = Field(
        default=None,
        description="ISO timestamp when generation started"
    )
    generation_completed_at: Optional[str] = Field(
        default=None,
        description="ISO timestamp when generation completed"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "block_number": 1,
                "block_title": "useState Fundamentals",
                "sub_blocks": [
                    {
                        "sub_block_number": 1,
                        "title": "What is useState?",
                        "content": "# What is useState?\n\n...",
                        "generation_timestamp": "2025-10-14T10:30:00Z"
                    }
                ],
                "quiz": {
                    "questions": [
                        {
                            "question": "What does useState return?",
                            "options": ["...", "...", "...", "..."],
                            "correct_answer_index": 1,
                            "explanation": "..."
                        }
                    ]
                },
                "generation_status": "completed",
                "error_message": None,
                "generation_started_at": "2025-10-14T10:28:00Z",
                "generation_completed_at": "2025-10-14T10:35:00Z"
            }
        }


class CourseContent(BaseModel):
    """
    Complete course with all generated content.

    This is the top-level structure stored in memory for each course.
    Maps block numbers to their content.
    """
    course_id: str = Field(description="Unique course identifier")
    topic: str = Field(description="Course topic")
    outline_title: str = Field(description="Course outline title")
    blocks: Dict[int, BlockContent] = Field(
        description="Map of block_number -> BlockContent"
    )
    total_blocks: int = Field(description="Total number of blocks in course")
    generation_started_at: str = Field(description="ISO timestamp when generation started")
    generation_completed_at: Optional[str] = Field(
        default=None,
        description="ISO timestamp when all blocks completed"
    )

    def is_complete(self) -> bool:
        """Check if all blocks have completed generation."""
        return all(
            block.generation_status == "completed"
            for block in self.blocks.values()
        )

    def get_progress(self) -> Dict[str, Any]:
        """Get generation progress statistics."""
        completed = sum(
            1 for block in self.blocks.values()
            if block.generation_status == "completed"
        )
        failed = sum(
            1 for block in self.blocks.values()
            if block.generation_status == "error"
        )
        generating = sum(
            1 for block in self.blocks.values()
            if block.generation_status == "generating"
        )
        pending = sum(
            1 for block in self.blocks.values()
            if block.generation_status == "pending"
        )

        return {
            "total_blocks": self.total_blocks,
            "completed_blocks": completed,
            "failed_blocks": failed,
            "generating_blocks": generating,
            "pending_blocks": pending,
            "is_complete": self.is_complete()
        }

    class Config:
        json_schema_extra = {
            "example": {
                "course_id": "uuid-string",
                "topic": "React Hooks",
                "outline_title": "React Hooks Fundamentals",
                "blocks": {
                    "1": {
                        "block_number": 1,
                        "block_title": "useState Fundamentals",
                        "sub_blocks": [],
                        "quiz": {"questions": []},
                        "generation_status": "completed"
                    }
                },
                "total_blocks": 5,
                "generation_started_at": "2025-10-14T10:00:00Z",
                "generation_completed_at": None
            }
        }


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def create_initial_module_state(
    block_number: int,
    block_title: str,
    sub_block_titles: List[str],
    course_context: Dict[str, Any],
    course_id: str
) -> ModuleState:
    """
    Create initial state for a Module Planning Agent.

    Args:
        block_number: Block number (1-based)
        block_title: Title of the learning block
        sub_block_titles: List of sub-block titles from course outline
        course_context: User context (topic, level, intent, responses)
        course_id: Parent course identifier

    Returns:
        Initialized ModuleState
    """
    return ModuleState(
        block_number=block_number,
        block_title=block_title,
        sub_block_titles=sub_block_titles,
        course_context=course_context,
        course_id=course_id,
        messages=[],
        completed_sub_blocks=[],
        search_count=0,
        current_iteration=0,
        quiz=None,
        generation_status="generating",
        error_message=None,
        current_agent_action="Initializing module agent..."
    )


def create_initial_block_content(
    block_number: int,
    block_title: str
) -> BlockContent:
    """
    Create initial BlockContent with pending status.

    Args:
        block_number: Block number (1-based)
        block_title: Title of the learning block

    Returns:
        BlockContent with pending status
    """
    # Create a placeholder quiz question to satisfy validation
    # This will be replaced when the actual quiz is generated
    placeholder_quiz = BlockQuiz(
        questions=[
            QuizQuestion(
                question="Placeholder question",
                options=["A", "B", "C", "D"],
                correct_answer_index=0,
                explanation="Placeholder explanation"
            )
        ]
    )

    return BlockContent(
        block_number=block_number,
        block_title=block_title,
        sub_blocks=[],
        quiz=placeholder_quiz,
        generation_status="pending",
        error_message=None,
        generation_started_at=None,
        generation_completed_at=None
    )
