# models/api_models.py

"""
Pydantic models for API request/response schemas.
Handles authentication, dashboard, and user-related data structures.
"""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, EmailStr

# ============================================================================
# AUTHENTICATION MODELS
# ============================================================================

class GoogleAuthRequest(BaseModel):
    """Request model for Google authentication"""
    id_token: str


class EmailAuthRequest(BaseModel):
    """Request model for email magic link authentication"""
    email: EmailStr


class MagicLinkVerifyRequest(BaseModel):
    """Request model for verifying magic link token"""
    token: str


class UserInfo(BaseModel):
    """User information returned in API responses"""
    id: int
    email: str
    name: str
    picture: Optional[str] = None
    role: str  # 'creator' | 'consumer'
    email_verified: bool
    auth_providers: List[str]  # ['google', 'email']
    created_at: datetime
    last_login: datetime

    class Config:
        from_attributes = True  # Allows creating from SQLAlchemy models


class TokenResponse(BaseModel):
    """Response model for successful authentication"""
    access_token: str
    token_type: str = "bearer"
    user: UserInfo


# ============================================================================
# DASHBOARD MODELS
# ============================================================================

class CourseSummary(BaseModel):
    """Summary of a course for dashboard display"""
    course_id: str
    title: str
    topic: str
    created_at: datetime
    updated_at: datetime
    current_stage: str
    blocks_completed: int
    blocks_total: int
    content_generation_completed: bool


class DashboardResponse(BaseModel):
    """Response model for dashboard endpoint"""
    courses: List[CourseSummary]
    total_courses: int


# ============================================================================
# ERROR MODELS (for consistency with frontend)
# ============================================================================

class ErrorResponse(BaseModel):
    """Standard error response format"""
    detail: str
