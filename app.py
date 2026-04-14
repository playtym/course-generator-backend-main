# app.py - FastAPI application for Course Creator

import asyncio
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional

import uvicorn
from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Configure structured logging immediately (before any other imports log)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s %(message)s',
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)

# Load environment variables
load_dotenv()

# PostgreSQL storage imports
from database import pg_storage
from database.database import AsyncSessionLocal
from database.db_models import User
from ingestion_experiments.models import (
    IngestionDocumentResponse,
    IngestionSessionResponse,
)

# Ingestion imports
from ingestion_experiments.service import (
    get_ingestion_session,
    list_ingestion_documents,
    process_ingestion_session,
    start_ingestion_session,
    upload_ingestion_document,
)
from models.api_models import (
    CourseSummary,
    DashboardResponse,
    EmailAuthRequest,
    GoogleAuthRequest,
    MagicLinkVerifyRequest,
    TokenResponse,
    UserInfo,
)
from models.content_models import CodeEvaluation, CodeSubmission, CodingExercise

# Import models from proper location
from models.scoping_models import CourseOutline, LearningBlock

# Authentication imports
from utils.auth import (
    create_jwt_token,
    create_verification_token,
    get_current_user,
    get_or_create_user_email,
    get_or_create_user_google,
    verify_google_token,
    verify_magic_link_token,
)

# FastAPI app initialization
app = FastAPI(
    title="Course Creator API",
    description="API for creating personalized learning courses",
    version="1.0.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json"
)

# CORS middleware - restrict to known frontend origins
_ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:3000,http://localhost:5173,http://127.0.0.1:3000,http://127.0.0.1:5173"
    ).split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Request-ID tracing middleware
@app.middleware("http")
async def add_request_id(request: Request, call_next):
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    start = time.monotonic()
    response: Response = await call_next(request)
    duration_ms = int((time.monotonic() - start) * 1000)
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "request completed",
        extra={"request_id": request_id, "method": request.method,
               "path": request.url.path, "status": response.status_code,
               "duration_ms": duration_ms}
    )
    return response


# Health check endpoints
@app.get("/healthz", tags=["ops"])
async def healthz():
    """Liveness probe — confirms the process is running."""
    return {"status": "ok"}


@app.get("/readyz", tags=["ops"])
async def readyz():
    """Readiness probe — confirms DB is reachable."""
    try:
        await pg_storage.get_storage_stats()
        return {"status": "ready"}
    except Exception as e:
        logger.error("Readiness check failed: %s", e)
        raise HTTPException(status_code=503, detail="Database not ready")


# Startup event - test database connectivity and start background tasks
@app.on_event("startup")
async def startup_event():
    """
    NOTE: Database schema is managed by Alembic migrations, NOT by this startup hook.
    Run `alembic upgrade head` before starting the application.

    This hook only tests connectivity and starts background tasks.
    """
    try:
        await pg_storage.get_storage_stats()
        logger.info("Database connection OK")
    except Exception as e:
        logger.warning("Database connectivity check failed at startup: %s", e)

    # Start background cleanup tasks
    from utils.thread_manager import cleanup_abandoned_threads_task
    from utils.magic_link_rate_limiter import cleanup_old_magic_link_rate_limits
    asyncio.create_task(cleanup_abandoned_threads_task())
    asyncio.create_task(_periodic_rate_limit_cleanup())


async def _periodic_rate_limit_cleanup():
    """Run magic-link rate-limit cleanup every 6 hours."""
    from utils.magic_link_rate_limiter import cleanup_old_magic_link_rate_limits
    while True:
        try:
            await cleanup_old_magic_link_rate_limits()
            logger.info("Magic-link rate-limit records cleaned up")
        except Exception as e:
            logger.warning("Rate-limit cleanup error: %s", e)
        await asyncio.sleep(6 * 3600)

# Pydantic models for API requests/responses

class StartCourseRequest(BaseModel):
    user_request: str

class CreateDraftRequest(BaseModel):
    user_request: Optional[str] = ""

class AddUrlRequest(BaseModel):
    url: str

class SubmitResponsesRequest(BaseModel):
    responses: List[str]

class APIResponse(BaseModel):
    success: bool
    course_id: Optional[str] = None
    langgraph_thread_id: Optional[str] = None  # Only needed temporarily for resuming workflow
    stage: Optional[str] = None
    message: str
    data: Optional[Dict[str, Any]] = None

class QuestionResponse(BaseModel):
    success: bool
    course_id: str
    langgraph_thread_id: str  # Frontend needs this to resume workflow
    stage: str
    message: str
    questions: List[str]
    topic: str

class CourseResponse(BaseModel):
    success: bool
    course_id: str
    stage: str
    message: str
    course_outline: Dict[str, Any]
    is_owner: Optional[bool] = True  # Default to True for backwards compatibility
    is_public: Optional[bool] = False  # Privacy status
    is_technical: Optional[bool] = False  # Whether this is a technical/coding course
    banner_image_url: Optional[str] = None  # Cloudinary URL for course banner

class EditOutlineRequest(BaseModel):
    prompt: str

# API Endpoints

@app.get("/")
async def root():
    """Health check endpoint"""
    return {"message": "Course Creator API is running"}


# ============================================================================
# AUTHENTICATION ENDPOINTS
# ============================================================================

@app.post("/auth/google", response_model=TokenResponse)
async def google_auth(request: GoogleAuthRequest):
    """
    Authenticate user with Google ID token.
    Verifies token, creates/updates user with account unification, and returns JWT.
    """
    try:
        # Verify Google ID token
        user_info = await verify_google_token(request.id_token)

        # Get or create user (unified by email)
        user = await get_or_create_user_google(
            google_id=user_info["google_id"],
            email=user_info["email"],
            name=user_info["name"],
            picture=user_info.get("picture")
        )

        # Generate JWT containing only user_id
        jwt_token = create_jwt_token(user.id)

        # Return JWT and user info
        return TokenResponse(
            access_token=jwt_token,
            token_type="bearer",
            user=UserInfo.model_validate(user)
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Authentication failed: {str(e)}")


@app.get("/auth/me", response_model=UserInfo)
async def get_current_user_info(current_user: User = Depends(get_current_user)):
    """
    Get current user information from JWT token.
    """
    return UserInfo.model_validate(current_user)


@app.get("/user/permissions")
async def get_user_permissions(current_user: User = Depends(get_current_user)):
    """
    Get current user's permissions and limits.
    Returns role, course creation status, course count, and limit.
    """
    from database.pg_storage import CREATOR_COURSE_LIMIT

    course_count = await pg_storage.get_user_course_count(current_user.id)
    can_create, message = await pg_storage.can_create_course(current_user.id)

    return {
        "role": current_user.role,
        "can_create_courses": can_create,
        "course_count": course_count,
        "course_limit": CREATOR_COURSE_LIMIT if current_user.role == "creator" else 0,
        "auth_providers": current_user.auth_providers,
        "message": message if not can_create else None
    }


# ============================================================================
# EMAIL AUTH ENDPOINTS
# ============================================================================

@app.post("/auth/email/request-magic-link")
async def request_magic_link(request: EmailAuthRequest):
    """
    Request a magic link for corporate email authentication.
    Validates email is corporate and sends magic link.
    """
    from utils.email_service import send_magic_link_email
    from utils.email_validator import get_friendly_error_message, validate_email_format

    email = request.email.lower().strip()

    # Validate email format
    if not validate_email_format(email):
        raise HTTPException(
            status_code=400,
            detail="Please enter a valid email address (like john@company.com)"
        )

    # Check if corporate email
    from utils.email_validator import is_corporate_email
    if not is_corporate_email(email):
        error_message = get_friendly_error_message(email)
        raise HTTPException(status_code=400, detail=error_message)

    # Get client IP
    client_ip = "unknown"

    # Create verification token
    token = await create_verification_token(email, client_ip)

    # Send magic link email
    await send_magic_link_email(email, token)

    return {
        "success": True,
        "message": "Magic link sent! Check your email inbox (and spam folder) for a link to sign in."
    }


@app.post("/auth/email/verify", response_model=TokenResponse)
async def verify_email_magic_link(verify_request: MagicLinkVerifyRequest):
    """
    Verify magic link token and authenticate user.
    Creates/updates user, returns JWT.
    """
    try:
        # Verify token and get email
        email = await verify_magic_link_token(verify_request.token)

        # Get or create user (unified by email)
        user = await get_or_create_user_email(email)

        # Generate JWT
        jwt_token = create_jwt_token(user.id)

        return TokenResponse(
            access_token=jwt_token,
            token_type="bearer",
            user=UserInfo.model_validate(user)
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Magic link verification failed: %s", e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Something went wrong during sign in. Please try requesting a new magic link."
        )


# ============================================================================
# DASHBOARD ENDPOINT
# ============================================================================

@app.get("/dashboard", response_model=DashboardResponse)
async def get_dashboard(current_user: User = Depends(get_current_user)):
    """
    Get user's dashboard with all their courses.
    """
    try:
        courses = await pg_storage.get_user_courses(current_user.id)

        course_summaries = [CourseSummary(**course) for course in courses]

        return DashboardResponse(
            courses=course_summaries,
            total_courses=len(course_summaries)
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load dashboard: {str(e)}")


@app.delete("/course/{course_id}")
async def delete_course(course_id: str, current_user: User = Depends(get_current_user)):
    """
    Delete a course (must be owned by current user).
    """
    try:
        success = await pg_storage.delete_course(course_id, current_user.id)

        if not success:
            raise HTTPException(status_code=404, detail="Course not found")

        return {"success": True, "detail": "Course deleted successfully"}

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to delete course: {str(e)}")


@app.get("/course/{course_id}/scoping")
async def get_course_scoping(course_id: str, current_user: User = Depends(get_current_user)):
    """
    Get scoping data for a course (initial prompt, clarifications, and responses).
    Returns the original user request and Q&A pairs.
    """
    try:
        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
        if not is_owner:
            raise HTTPException(status_code=404, detail="Course not found")

        # Get scoping data
        scoping_result = await pg_storage.get_scoping_data(course_id, current_user.id)

        scoping_data = None
        if scoping_result and scoping_result.get("scoping_data"):
            scoping_data = scoping_result["scoping_data"]
        else:
            # Fallback: Try to get from final_state for older courses
            final_state = await pg_storage.get_final_course_state(course_id, current_user.id)
            if final_state:
                # Check if final_state has the scoping information
                if final_state.get("user_request") or final_state.get("clarification_questions"):
                    scoping_data = final_state

        if not scoping_data:
            return {
                "success": True,
                "course_id": course_id,
                "user_request": None,
                "clarifications": [],
                "message": "No scoping data available for this course"
            }

        # Extract user request
        user_request = scoping_data.get("user_request")

        # Extract clarification questions and responses from final_approved_scope
        clarifications = []
        final_approved_scope = scoping_data.get("final_approved_scope", {})
        user_clarifications = final_approved_scope.get("user_clarifications", [])

        for clarification in user_clarifications:
            if isinstance(clarification, dict):
                question = clarification.get("question")
                answer = clarification.get("answer")
                if question and answer:
                    clarifications.append({
                        "question": question,
                        "response": answer
                    })

        return {
            "success": True,
            "course_id": course_id,
            "user_request": user_request,
            "clarifications": clarifications
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error in endpoint", exc_info=True)
        logger.error("Error in endpoint", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to fetch scoping data: {str(e)}")


# ============================================================================
# COURSE CREATION ENDPOINTS (now with authentication)
# ============================================================================

@app.get("/status/{course_id}", response_model=APIResponse)
async def get_status(course_id: str, current_user: User = Depends(get_current_user)):
    """
    Get the current status of a course creation session (PROTECTED - requires authentication).
    Use this to check progress or retrieve questions/results.
    """
    try:
        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
        if not is_owner:
            raise HTTPException(status_code=404, detail="Course not found")

        # Get state directly from database (no scoping_api dependency)
        state = await pg_storage.get_final_course_state(course_id, current_user.id)

        if not state:
            raise HTTPException(status_code=404, detail="Course not found")

        current_stage = state.get("current_stage", "unknown")

        # Prepare response based on current stage
        if current_stage == "waiting_for_user_input":
            questions = state.get("clarification_questions")
            extracted_entities = state.get("extracted_entities", {})

            # Handle both Pydantic model and dict (from database deserialization)
            if questions:
                if isinstance(questions, dict):
                    questions_list = questions.get("questions", [])
                else:
                    questions_list = questions.questions
            else:
                questions_list = []

            # Handle extracted_entities
            if isinstance(extracted_entities, dict):
                topic = extracted_entities.get("topic", "Unknown")
            else:
                topic = extracted_entities.topic if extracted_entities else "Unknown"

            return APIResponse(
                success=True,
                course_id=course_id,
                stage=current_stage,
                message="Waiting for user responses to clarification questions",
                data={
                    "questions": questions_list,
                    "topic": topic
                }
            )

        elif current_stage == "completed":
            course_outline = state.get("course_outline")

            # Handle both Pydantic model and dict (from database deserialization)
            if course_outline:
                if isinstance(course_outline, dict):
                    outline_data = course_outline
                else:
                    # Pydantic model
                    outline_data = {
                        "title": course_outline.title,
                        "learning_blocks": course_outline.learning_blocks
                    }
            else:
                outline_data = {}

            # Get is_technical from database column (injected by get_final_course_state)
            is_technical = state.get("_is_technical", False)

            return APIResponse(
                success=True,
                course_id=course_id,
                stage=current_stage,
                message="Course creation completed successfully",
                data={
                    "course_outline": outline_data,
                    "is_technical": is_technical
                }
            )

        else:
            # Still processing
            return APIResponse(
                success=True,
                course_id=course_id,
                stage=current_stage,
                message=f"Course creation in progress: {current_stage}",
                data={"current_stage": current_stage}
            )
            
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error in endpoint", exc_info=True)
        logger.error("Error in endpoint", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error getting status: {str(e)}")

@app.get("/agent-progress/{course_id}")
async def get_agent_progress(course_id: str, module_id: Optional[str] = None, current_user: User = Depends(get_current_user)):
    """
    Get real-time agent progress updates (PROTECTED - requires authentication).
    Frontend should poll this endpoint while focused on a specific agent.

    Usage:
    - Course planning: GET /agent-progress/{course_id}
    - Module generation: GET /agent-progress/{course_id}?module_id=block_1

    Each agent updates generic state fields:
    - current_agent_action: what the agent is currently doing
    - agent_search_count: how many searches performed

    Module-specific agents can namespace their state:
    - modules[block_1][current_action]
    - modules[block_1][search_count]
    """
    try:
        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
        if not is_owner:
            raise HTTPException(status_code=404, detail="Session not found")
        # Try to get from cache first (for real-time updates during agent execution)
        # cached_state = get_agent_cache_state(course_id)
        cached_state = None  # Temporarily disabled

        if cached_state:
            # Agent is currently running, return cached state
            response_data = {
                "success": True,
                "course_id": course_id,
                "module_id": module_id,
                "stage": "agent_planning",
                "is_agent_active": cached_state["is_agent_active"],
                "current_action": cached_state["current_agent_action"],
                "search_count": cached_state["agent_search_count"],
                "is_completed": cached_state["is_completed"]
            }
            return response_data

        # Fall back to database state (agent hasn't started or already finished)
        state = await pg_storage.get_final_course_state(course_id, current_user.id)

        if not state:
            raise HTTPException(status_code=404, detail="Session not found")

        current_stage = state.get("current_stage", "unknown")

        # If module_id provided, get module-specific agent state
        if module_id:
            # Future: module agents will store state like state["modules"][module_id]
            modules = state.get("modules", {})
            module_state = modules.get(module_id, {})

            current_action = module_state.get("current_agent_action", "")
            search_count = module_state.get("agent_search_count", 0)
            is_agent_active = module_state.get("is_generating", False)

        else:
            # Course-level agent state (current course planning agent)
            current_action = state.get("current_agent_action", "")
            search_count = state.get("agent_search_count", 0)
            is_agent_active = current_stage in ["agent_planning", "processing_responses"]

        return {
            "success": True,
            "course_id": course_id,
            "module_id": module_id,
            "stage": current_stage,
            "is_agent_active": is_agent_active,
            "current_action": current_action,
            "search_count": search_count,
            "is_completed": current_stage == "completed"
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting agent progress: {str(e)}")

@app.get("/course/{course_id}", response_model=CourseResponse)
async def get_course(course_id: str, current_user: User = Depends(get_current_user)):
    """
    Get the final course outline for a completed session (PROTECTED - requires authentication).
    Only works for sessions that have reached 'completed' stage.

    PRIVACY: Courses are private by default. Non-owners can only access if is_public=True.
    """
    try:
        # Check ownership status
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)

        # If not owner, check if course is public
        if not is_owner:
            is_public = await pg_storage.is_course_public(course_id)
            if not is_public:
                raise HTTPException(status_code=404, detail="Course not found")

            # Log access for audit trail (non-owner viewing public course)
            await pg_storage.log_course_view(course_id, current_user.id)

        # Get course state
        state = await pg_storage.get_final_course_state(course_id, user_id=None, skip_ownership_check=True)

        if not state:
            raise HTTPException(status_code=404, detail="Course not found")
        
        current_stage = state.get("current_stage")
        
        if current_stage != "completed":
            raise HTTPException(
                status_code=400,
                detail=f"Course not ready. Current stage: {current_stage}"
            )
        
        course_outline = state.get("course_outline")

        if not course_outline:
            raise HTTPException(status_code=500, detail="Course outline not found in completed session")

        # Handle both Pydantic model and dict (from database deserialization)
        if isinstance(course_outline, dict):
            outline_data = course_outline
        else:
            # Pydantic model
            outline_data = {
                "title": course_outline.title,
                "learning_blocks": course_outline.learning_blocks
            }

        # Get privacy status and technical status
        is_public = await pg_storage.is_course_public(course_id)

        # Get is_technical from database column (injected by get_final_course_state)
        is_technical = state.get("_is_technical", False)

        # Get banner_image_url from database column (injected by get_final_course_state)
        banner_image_url = state.get("_banner_image_url", None)

        return CourseResponse(
            success=True,
            course_id=course_id,
            stage=current_stage,
            message="Course retrieved successfully",
            course_outline=outline_data,
            is_owner=is_owner,
            is_public=is_public,
            is_technical=is_technical,
            banner_image_url=banner_image_url
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error in endpoint", exc_info=True)
        logger.error("Error in endpoint", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error retrieving course: {str(e)}")


@app.post("/course/{course_id}/outline/edit")
async def edit_course_outline(
    course_id: str,
    request: EditOutlineRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Edit the full course outline using LLM (PROTECTED - requires authentication).
    Only works when current_stage == "completed" (before content generation).

    Request body:
        {"prompt": "Description of changes to make"}

    Returns:
        {"success": true, "data": {"course_outline": {...}}}
    """
    try:
        # Validate prompt is not empty
        if not request.prompt or not request.prompt.strip():
            raise HTTPException(status_code=400, detail="Edit prompt cannot be empty")

        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
        if not is_owner:
            raise HTTPException(status_code=404, detail="Course not found")

        # Get current course state
        state = await pg_storage.get_final_course_state(course_id, user_id=current_user.id)
        if not state:
            raise HTTPException(status_code=404, detail="Course not found")

        # Validate stage - only allow edits when completed (before content generation)
        current_stage = state.get("current_stage")
        if current_stage != "completed":
            raise HTTPException(
                status_code=400,
                detail=f"Cannot edit outline at stage '{current_stage}'. Edits only allowed when stage is 'completed' (before content generation)."
            )

        # Get current outline
        current_outline = state.get("course_outline")
        if not current_outline:
            raise HTTPException(status_code=500, detail="Course outline not found")

        # Convert Pydantic model to dict if needed
        if not isinstance(current_outline, dict):
            current_outline = current_outline.model_dump()

        # Use Claude to edit the outline
        import json

        from pydantic import ValidationError

        from prompts import (
            EDIT_FULL_OUTLINE_SYSTEM_PROMPT,
            EDIT_FULL_OUTLINE_USER_PROMPT,
        )
        from utils.clients import create_claude_client

        claude_client = create_claude_client(api_key=os.getenv("ANTHROPIC_API_KEY"))

        # Format prompts
        user_prompt = EDIT_FULL_OUTLINE_USER_PROMPT.format(
            current_outline=json.dumps(current_outline, indent=2),
            edit_prompt=request.prompt
        )

        messages = [
            {"role": "user", "content": EDIT_FULL_OUTLINE_SYSTEM_PROMPT + "\n\n" + user_prompt}
        ]

        # Call Claude with structured output
        edited_outline = claude_client.call_structured(messages, CourseOutline)

        # Renumber blocks to ensure sequential ordering
        for idx, block in enumerate(edited_outline.learning_blocks, start=1):
            block.block_number = idx

        # Convert to dict for storage
        edited_outline_dict = edited_outline.model_dump()

        # Save to database
        success = await pg_storage.update_course_outline_in_session(
            course_id=course_id,
            user_id=current_user.id,
            updated_outline=edited_outline_dict
        )

        if not success:
            raise HTTPException(status_code=500, detail="Failed to save updated outline")

        return {
            "success": True,
            "data": {
                "course_outline": edited_outline_dict
            },
            "message": "Course outline updated successfully"
        }

    except HTTPException:
        raise
    except ValidationError as e:
        raise HTTPException(status_code=500, detail=f"LLM output validation failed: {str(e)}")
    except Exception as e:
        logger.error("Exception in /course/outline/edit: %s", str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error editing course outline: {str(e)}")


@app.post("/course/{course_id}/outline/block/{block_index}/edit")
async def edit_block_in_outline(
    course_id: str,
    block_index: int,
    request: EditOutlineRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Edit a single block within the course outline using LLM (PROTECTED - requires authentication).
    Only works when current_stage == "completed" (before content generation).

    Request body:
        {"prompt": "Description of changes to make to this block"}

    Returns:
        {"success": true, "data": {"block": {...}}}
    """
    try:
        # Validate prompt is not empty
        if not request.prompt or not request.prompt.strip():
            raise HTTPException(status_code=400, detail="Edit prompt cannot be empty")

        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
        if not is_owner:
            raise HTTPException(status_code=404, detail="Course not found")

        # Get current course state
        state = await pg_storage.get_final_course_state(course_id, user_id=current_user.id)
        if not state:
            raise HTTPException(status_code=404, detail="Course not found")

        # Validate stage - only allow edits when completed (before content generation)
        current_stage = state.get("current_stage")
        if current_stage != "completed":
            raise HTTPException(
                status_code=400,
                detail=f"Cannot edit outline at stage '{current_stage}'. Edits only allowed when stage is 'completed' (before content generation)."
            )

        # Get current outline
        current_outline = state.get("course_outline")
        if not current_outline:
            raise HTTPException(status_code=500, detail="Course outline not found")

        # Convert Pydantic model to dict if needed
        if not isinstance(current_outline, dict):
            current_outline = current_outline.model_dump()

        # Validate block index
        blocks = current_outline.get("learning_blocks", [])
        if block_index < 0 or block_index >= len(blocks):
            raise HTTPException(
                status_code=400,
                detail=f"Block index {block_index} out of range (valid: 0-{len(blocks)-1})"
            )

        current_block = blocks[block_index]

        # Use Claude to edit the block
        import json

        from pydantic import ValidationError

        from prompts import (
            EDIT_SINGLE_BLOCK_SYSTEM_PROMPT,
            EDIT_SINGLE_BLOCK_USER_PROMPT,
        )
        from utils.clients import create_claude_client

        claude_client = create_claude_client(api_key=os.getenv("ANTHROPIC_API_KEY"))

        # Format prompts
        user_prompt = EDIT_SINGLE_BLOCK_USER_PROMPT.format(
            current_block=json.dumps(current_block, indent=2),
            edit_prompt=request.prompt
        )

        messages = [
            {"role": "user", "content": EDIT_SINGLE_BLOCK_SYSTEM_PROMPT + "\n\n" + user_prompt}
        ]

        # Call Claude with structured output
        edited_block = claude_client.call_structured(messages, LearningBlock)

        # Ensure block_number matches the position (1-based)
        edited_block.block_number = block_index + 1

        # Update the outline with the edited block
        blocks[block_index] = edited_block.model_dump()
        updated_outline_dict = {
            "title": current_outline.get("title"),
            "learning_blocks": blocks
        }

        # Validate full outline
        updated_outline = CourseOutline(**updated_outline_dict)
        updated_outline_dict = updated_outline.model_dump()

        # Save to database
        success = await pg_storage.update_course_outline_in_session(
            course_id=course_id,
            user_id=current_user.id,
            updated_outline=updated_outline_dict
        )

        if not success:
            raise HTTPException(status_code=500, detail="Failed to save updated outline")

        return {
            "success": True,
            "data": {
                "block": edited_block.model_dump()
            },
            "message": "Block updated successfully"
        }

    except HTTPException:
        raise
    except ValidationError as e:
        raise HTTPException(status_code=500, detail=f"LLM output validation failed: {str(e)}")
    except Exception as e:
        logger.error("Exception in /course/outline/block/edit: %s", str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error editing block: {str(e)}")


@app.delete("/course/{course_id}/outline/block/{block_index}")
async def delete_block_from_outline(
    course_id: str,
    block_index: int,
    current_user: User = Depends(get_current_user)
):
    """
    Delete a block from the course outline (PROTECTED - requires authentication).
    Only works when current_stage == "completed" (before content generation).

    Removes the specified block and renumbers remaining blocks sequentially.

    Returns:
        {"success": true, "data": {"course_outline": {...}}}
    """
    try:
        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
        if not is_owner:
            raise HTTPException(status_code=404, detail="Course not found")

        # Get current course state
        state = await pg_storage.get_final_course_state(course_id, user_id=current_user.id)
        if not state:
            raise HTTPException(status_code=404, detail="Course not found")

        # Validate stage - only allow deletes when completed (before content generation)
        current_stage = state.get("current_stage")
        if current_stage != "completed":
            raise HTTPException(
                status_code=400,
                detail=f"Cannot delete blocks at stage '{current_stage}'. Deletes only allowed when stage is 'completed' (before content generation)."
            )

        # Get current outline
        current_outline = state.get("course_outline")
        if not current_outline:
            raise HTTPException(status_code=500, detail="Course outline not found")

        # Convert Pydantic model to dict if needed
        if not isinstance(current_outline, dict):
            current_outline = current_outline.model_dump()

        # Validate block index
        blocks = current_outline.get("learning_blocks", [])
        if block_index < 0 or block_index >= len(blocks):
            raise HTTPException(
                status_code=400,
                detail=f"Block index {block_index} out of range (valid: 0-{len(blocks)-1})"
            )

        # Check if this is the last block
        if len(blocks) == 1:
            raise HTTPException(
                status_code=400,
                detail="Cannot delete the last block. Course must have at least one block."
            )

        # Remove the block
        blocks.pop(block_index)

        # Renumber remaining blocks
        for idx, block in enumerate(blocks, start=1):
            block['block_number'] = idx

        # Create updated outline
        updated_outline_dict = {
            "title": current_outline.get("title"),
            "learning_blocks": blocks
        }

        # Validate full outline
        from pydantic import ValidationError
        updated_outline = CourseOutline(**updated_outline_dict)
        updated_outline_dict = updated_outline.model_dump()

        # Save to database
        success = await pg_storage.update_course_outline_in_session(
            course_id=course_id,
            user_id=current_user.id,
            updated_outline=updated_outline_dict
        )

        if not success:
            raise HTTPException(status_code=500, detail="Failed to save updated outline")

        return {
            "success": True,
            "data": {
                "course_outline": updated_outline_dict
            },
            "message": f"Block deleted successfully. {len(blocks)} blocks remaining."
        }

    except HTTPException:
        raise
    except ValidationError as e:
        raise HTTPException(status_code=500, detail=f"Outline validation failed: {str(e)}")
    except Exception as e:
        logger.error("Exception in /course/outline/block/delete: %s", str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error deleting block: {str(e)}")


@app.delete("/course/{course_id}/outline/block/{block_index}/sub-block/{sub_block_index}")
async def delete_sub_block_from_block(
    course_id: str,
    block_index: int,
    sub_block_index: int,
    current_user: User = Depends(get_current_user)
):
    """
    Delete a sub-block from a specific block (PROTECTED - requires authentication).
    Only works when current_stage == "completed" (before content generation).

    Removes the specified sub-block from the block.

    Returns:
        {"success": true, "data": {"block": {...}}}
    """
    try:
        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
        if not is_owner:
            raise HTTPException(status_code=404, detail="Course not found")

        # Get current course state
        state = await pg_storage.get_final_course_state(course_id, user_id=current_user.id)
        if not state:
            raise HTTPException(status_code=404, detail="Course not found")

        # Validate stage - only allow deletes when completed (before content generation)
        current_stage = state.get("current_stage")
        if current_stage != "completed":
            raise HTTPException(
                status_code=400,
                detail=f"Cannot delete sub-blocks at stage '{current_stage}'. Deletes only allowed when stage is 'completed' (before content generation)."
            )

        # Get current outline
        current_outline = state.get("course_outline")
        if not current_outline:
            raise HTTPException(status_code=500, detail="Course outline not found")

        # Convert Pydantic model to dict if needed
        if not isinstance(current_outline, dict):
            current_outline = current_outline.model_dump()

        # Validate block index
        blocks = current_outline.get("learning_blocks", [])
        if block_index < 0 or block_index >= len(blocks):
            raise HTTPException(
                status_code=400,
                detail=f"Block index {block_index} out of range (valid: 0-{len(blocks)-1})"
            )

        current_block = blocks[block_index]
        sub_blocks = current_block.get("sub_blocks", [])

        # Validate sub-block index
        if sub_block_index < 0 or sub_block_index >= len(sub_blocks):
            raise HTTPException(
                status_code=400,
                detail=f"Sub-block index {sub_block_index} out of range (valid: 0-{len(sub_blocks)-1})"
            )

        # Check if this is the last sub-block
        if len(sub_blocks) <= 2:
            raise HTTPException(
                status_code=400,
                detail="Cannot delete sub-block. Each block must have at least 2 sub-blocks."
            )

        # Remove the sub-block
        sub_blocks.pop(sub_block_index)
        current_block["sub_blocks"] = sub_blocks

        # Update the block in the outline
        blocks[block_index] = current_block
        updated_outline_dict = {
            "title": current_outline.get("title"),
            "learning_blocks": blocks
        }

        # Validate full outline
        from pydantic import ValidationError

        updated_outline = CourseOutline(**updated_outline_dict)
        updated_outline_dict = updated_outline.model_dump()

        # Get the updated block for response
        updated_block = LearningBlock(**blocks[block_index])

        # Save to database
        success = await pg_storage.update_course_outline_in_session(
            course_id=course_id,
            user_id=current_user.id,
            updated_outline=updated_outline_dict
        )

        if not success:
            raise HTTPException(status_code=500, detail="Failed to save updated outline")

        return {
            "success": True,
            "data": {
                "block": updated_block.model_dump()
            },
            "message": f"Sub-block deleted successfully. {len(sub_blocks)} sub-blocks remaining."
        }

    except HTTPException:
        raise
    except ValidationError as e:
        raise HTTPException(status_code=500, detail=f"Validation failed: {str(e)}")
    except Exception as e:
        logger.error("Exception in /course/outline/block/sub-block/delete: %s", str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error deleting sub-block: {str(e)}")


@app.delete("/session/{course_id}")
async def cleanup_session(course_id: str, current_user: User = Depends(get_current_user)):
    """
    Clean up a session (optional - MemorySaver handles this automatically)
    This is mainly for explicit cleanup if needed.
    """
    try:
        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
        if not is_owner:
            raise HTTPException(status_code=404, detail="Session not found")

        state = await pg_storage.get_final_course_state(course_id, current_user.id)

        if not state:
            raise HTTPException(status_code=404, detail="Session not found")

        # Note: MemorySaver doesn't have a direct delete method
        # Sessions will naturally expire from memory
        # This endpoint exists for API completeness

        return {"success": True, "message": "Session cleanup requested"}

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error cleaning up session: {str(e)}")


# ============================================================================
# NEW SCOPING AGENT ENDPOINTS
# ============================================================================

# Import new scoping agent functions and thread management
from scoping_agent import start_scoping as scoping_agent_start
from scoping_agent import submit_responses as scoping_agent_submit_responses
from scoping_agent import submit_scope_approval
from utils.thread_manager import (
    cleanup_thread,
    create_scoping_thread,
    get_langgraph_thread_id,
    get_thread_metadata,
    update_thread_activity,
    verify_thread_ownership,
)


class StartScopingRequest(BaseModel):
    user_request: str
    time_constraint_minutes: Optional[int] = None
    course_id: Optional[str] = None


class SubmitClarificationRequest(BaseModel):
    responses: List[str]


class ApproveScopeRequest(BaseModel):
    approved: bool
    feedback: Optional[str] = None


class StartCoursePlanningRequest(BaseModel):
    scoping_output: Dict[str, Any]


@app.post("/start-scoping")
async def start_scoping_endpoint(
    request: StartScopingRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Start the new scoping workflow with negotiation support.
    Returns scoping_thread_id for subsequent requests.
    """
    try:
        # Check if user can create course
        can_create, error_message = await pg_storage.can_create_course(current_user.id)

        if not can_create:
            raise HTTPException(status_code=403, detail=error_message)

        # Create thread with user ownership
        scoping_thread_id, langgraph_thread_id = await create_scoping_thread(current_user.id)

        # Get ingestion summary if course_id provided
        ingestion_summary_text = None
        if request.course_id:
            from ingestion_experiments.context_formatter import format_ingestion_summary
            ingestion_summary = await pg_storage.get_latest_ingestion_summary_for_course(request.course_id, current_user.id)
            if ingestion_summary:
                ingestion_summary_text = format_ingestion_summary(ingestion_summary)

        # Start scoping using scoping_agent.py with the thread_id we created
        returned_thread_id, result = scoping_agent_start(
            request.user_request,
            request.time_constraint_minutes,
            thread_id=langgraph_thread_id,  # Pass our thread ID
            course_id=request.course_id,
            ingestion_summary_text=ingestion_summary_text
        )

        # Verify they match (sanity check)
        assert returned_thread_id == langgraph_thread_id, "Thread ID mismatch!"

        # Check validation status
        if result.get("status") in ["rejected", "needs_revision"]:
            # Validation failed - cleanup thread and return error
            await cleanup_thread(scoping_thread_id)
            return {
                "success": False,
                "status": result["status"],
                "feedback": result["feedback"],
                "resolutions": result.get("resolutions", [])
            }

        # Success - return thread ID and current state
        state = result.get("state", {})
        stage = "validating"

        # Determine current stage
        if state.get("clarification_questions"):
            stage = "questions"
        elif state.get("proposed_scope"):
            stage = "proposal"

        return {
            "success": True,
            "scoping_thread_id": scoping_thread_id,
            "stage": stage,
            "state": {
                "extracted_info": state.get("extracted_info").__dict__ if state.get("extracted_info") else {},
                "clarification_questions": state.get("clarification_questions").questions if state.get("clarification_questions") else None,
                "proposed_scope": state.get("proposed_scope").__dict__ if state.get("proposed_scope") else None
            }
        }

    except Exception as e:
        logger.error("Exception in /start-scoping: %s", str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error starting scoping: {str(e)}")


@app.post("/submit-clarification/{scoping_thread_id}")
async def submit_clarification_endpoint(
    scoping_thread_id: str,
    request: SubmitClarificationRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Submit clarification responses and continue scoping workflow.
    """
    try:
        # Verify thread ownership
        if not await verify_thread_ownership(scoping_thread_id, current_user.id):
            raise HTTPException(status_code=404, detail="Scoping session not found")

        # Update activity
        await update_thread_activity(scoping_thread_id)

        # Get LangGraph thread ID
        langgraph_thread_id = await get_langgraph_thread_id(scoping_thread_id)
        if not langgraph_thread_id:
            raise HTTPException(status_code=404, detail="Scoping session not found")

        # Submit responses to scoping agent
        final_state = scoping_agent_submit_responses(langgraph_thread_id, request.responses)

        # Determine current stage
        stage = "processing"
        if final_state.get("clarification_questions"):
            stage = "questions"
        elif final_state.get("proposed_scope"):
            stage = "proposal"
        elif final_state.get("scoping_complete"):
            stage = "approved"

        return {
            "success": True,
            "stage": stage,
            "state": {
                "clarification_questions": final_state.get("clarification_questions").questions if final_state.get("clarification_questions") else None,
                "proposed_scope": final_state.get("proposed_scope").__dict__ if final_state.get("proposed_scope") else None,
                "scoping_output": final_state.get("scoping_output").__dict__ if final_state.get("scoping_output") else None
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Exception in /submit-clarification: %s", str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error submitting clarification: {str(e)}")


@app.post("/approve-scope/{scoping_thread_id}")
async def approve_scope_endpoint(
    scoping_thread_id: str,
    request: ApproveScopeRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Approve or reject the proposed scope.
    If rejected, agent will revise (up to 3 rounds).
    If approved, scoping is complete.
    """
    try:
        # Verify thread ownership
        if not await verify_thread_ownership(scoping_thread_id, current_user.id):
            raise HTTPException(status_code=404, detail="Scoping session not found")

        # Update activity
        await update_thread_activity(scoping_thread_id)

        # Get LangGraph thread ID
        langgraph_thread_id = await get_langgraph_thread_id(scoping_thread_id)
        if not langgraph_thread_id:
            raise HTTPException(status_code=404, detail="Scoping session not found")

        # Submit approval/rejection
        final_state = submit_scope_approval(
            langgraph_thread_id,
            request.approved,
            request.feedback
        )

        # Check for max rounds reached
        if final_state.get("status") == "max_rounds_reached":
            # Cleanup thread
            await cleanup_thread(scoping_thread_id)

            return {
                "success": False,
                "status": "max_rounds_reached",
                "message": final_state.get("message"),
                "graceful_exit": True
            }

        # Check if approved
        if request.approved and final_state.get("scoping_complete"):
            # Save scoping data to database
            scoping_output = final_state.get("scoping_output")
            if scoping_output:
                # Helper to convert Pydantic models to dicts
                def serialize_pydantic(obj):
                    if hasattr(obj, 'model_dump'):
                        return obj.model_dump()
                    elif hasattr(obj, '__dict__'):
                        return obj.__dict__
                    else:
                        return obj

                # Build scoping_data for persistence
                scoping_data = {
                    "user_request": final_state.get("user_request"),
                    "extracted_info": serialize_pydantic(final_state.get("extracted_info")) if final_state.get("extracted_info") else {},
                    "research_summary": final_state.get("research_notes", ""),
                    "clarification_questions": [q for q in (final_state.get("clarification_questions").questions if final_state.get("clarification_questions") else [])],
                    "clarification_answers": [c.get("answer") for c in final_state.get("user_clarifications", [])],
                    "negotiation_history": final_state.get("negotiation_history", []),
                    "final_approved_scope": serialize_pydantic(scoping_output),
                    "total_negotiation_rounds": final_state.get("negotiation_round", 0)
                }

                # Generate course_id for database storage
                course_id = str(uuid.uuid4())

                # Save to database
                success = await pg_storage.save_scoping_data(
                    course_id,
                    current_user.id,
                    scoping_data,
                    scoping_output.time_constraint_minutes if hasattr(scoping_output, 'time_constraint_minutes') else None
                )

                if not success:
                    logger.warning("Failed to save scoping data to database")

                # Cleanup thread
                await cleanup_thread(scoping_thread_id)

                return {
                    "success": True,
                    "status": "approved",
                    "course_id": course_id,
                    "scoping_output": scoping_output.__dict__ if hasattr(scoping_output, '__dict__') else scoping_output
                }

        # Rejected - agent will revise
        stage = "processing"
        if final_state.get("proposed_scope"):
            stage = "proposal"
        elif final_state.get("clarification_questions"):
            stage = "questions"

        return {
            "success": True,
            "status": "revising",
            "stage": stage,
            "negotiation_round": final_state.get("negotiation_round", 0),
            "state": {
                "proposed_scope": final_state.get("proposed_scope").__dict__ if final_state.get("proposed_scope") else None,
                "clarification_questions": final_state.get("clarification_questions").questions if final_state.get("clarification_questions") else None
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Exception in /approve-scope: %s", str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error processing scope approval: {str(e)}")


async def run_course_planning_in_background(course_id: str, scoping_output_dict: dict, user_id: int):
    """Background task to run course planning agent and save results"""
    try:
        from course_planning_agent import generate_course_outline
        from scoping_agent import ScopingOutput

        logger.info("Starting course planning for course_id=%s", course_id)

        # Convert dict to ScopingOutput Pydantic model
        # Preserve ingestion_summary so the course planning agent can use the
        # uploaded-PDF context when designing the block structure.
        scoping_output = ScopingOutput(
            topic=scoping_output_dict["topic"],
            current_user_level=scoping_output_dict.get("current_user_level"),
            intent=scoping_output_dict.get("intent"),
            is_technical=scoping_output_dict.get("is_technical", False),
            time_constraint_minutes=scoping_output_dict.get("time_constraint_minutes"),
            block_topics=scoping_output_dict["block_topics"],
            research_summary=scoping_output_dict.get("research_summary", ""),
            user_clarifications=scoping_output_dict.get("user_clarifications", []),
            ingestion_summary=scoping_output_dict.get("ingestion_summary")
        )

        # Run the course planning agent (synchronous, so wrap in asyncio.to_thread)
        course_outline = await asyncio.to_thread(generate_course_outline, scoping_output)

        # Build final state for database (matching old format)
        # NOTE: is_technical is NOT stored here - it's immutable in the database column
        # and was already set during save_scoping_data
        final_state = {
            "course_id": course_id,
            "user_id": user_id,
            "current_stage": "completed",
            "original_request": scoping_output.topic,
            "course_outline": course_outline.model_dump()
        }

        # Save to database
        success = await pg_storage.save_final_course_state(course_id, user_id, final_state)

        if success:
            logger.info("Course planning completed and saved for course_id=%s", course_id)
        else:
            logger.warning("Failed to save course planning results for course_id=%s", course_id)

    except Exception as e:
        logger.error("Course planning failed for course_id=%s: %s", course_id, e, exc_info=True)


@app.post("/start-course-planning")
async def start_course_planning_endpoint(
    request: StartCoursePlanningRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user)
):
    """
    Start course planning with approved scoping output.
    Runs course planning agent in background and saves results to database.
    Frontend should poll /status/{course_id} to check completion.
    """
    try:
        # The course_id should come from the frontend (it was returned by /approve-scope)
        scoping_output_dict = request.scoping_output

        # Extract or validate course_id
        course_id = scoping_output_dict.get("course_id")
        if not course_id:
            raise HTTPException(status_code=400, detail="course_id missing in scoping_output")

        logger.info("Starting course planning for course_id=%s, user_id=%s", course_id, current_user.id)

        # Start course planning in background
        background_tasks.add_task(
            run_course_planning_in_background,
            course_id,
            scoping_output_dict,
            current_user.id
        )

        return {
            "success": True,
            "course_id": course_id,
            "stage": "planning",
            "message": "Course planning started. Use /status/{course_id} to check progress."
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Exception in /start-course-planning: %s", str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error starting course planning: {str(e)}")


@app.get("/scoping-state/{scoping_thread_id}")
async def get_scoping_state_endpoint(
    scoping_thread_id: str,
    current_user: User = Depends(get_current_user)
):
    """
    Get current state of a scoping thread.
    Useful for recovery or debugging.
    """
    try:
        # Verify thread ownership
        if not await verify_thread_ownership(scoping_thread_id, current_user.id):
            raise HTTPException(status_code=404, detail="Scoping session not found")

        # Get thread metadata
        metadata = await get_thread_metadata(scoping_thread_id)
        if not metadata:
            raise HTTPException(status_code=404, detail="Scoping session not found")

        return {
            "success": True,
            "scoping_thread_id": scoping_thread_id,
            "created_at": metadata["created_at"].isoformat(),
            "last_updated": metadata["last_activity"].isoformat(),
            "status": "active"
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error retrieving scoping state: {str(e)}")


# ============================================================================
# CONTENT GENERATION ENDPOINTS (NEW)
# ============================================================================

# Import content generation functions
from content_generation import (
    build_course_context_from_state,
    generate_all_blocks_parallel,
    get_generation_status,
    submit_quiz_answers,
)


class SubmitQuizRequest(BaseModel):
    """Request model for quiz submission"""
    answers: List[int]  # List of answer indices (0-3)


async def generate_and_save_banner(course_id: str, user_id: int, course_title: str, topic: str):
    """Separate task to generate and save banner image (runs in parallel with content generation)"""
    try:
        from visual_tools.banner_generator import generate_course_banner

        logger.info("Starting banner generation for course %s", course_id)

        # Generate banner (uploads to Cloudinary and returns URL)
        banner_url = await generate_course_banner(
            course_title=course_title,
            topic=topic
        )

        if banner_url:
            # Save banner URL to dedicated database column
            success = await pg_storage.save_banner_url(course_id, user_id, banner_url)
            if success:
                logger.info("Operation completed")
            else:
                logger.warning("Unexpected state in banner generation")
        else:
            logger.warning("Unexpected state in banner generation")

    except Exception as e:
        logger.error("Error in endpoint", exc_info=True)
        import traceback
        traceback.print_exc()


async def run_content_generation_in_background(course_id: str, user_id: int):
    """Background task to generate course content"""
    try:
        # Get course state from PostgreSQL
        state = await pg_storage.get_final_course_state(course_id, user_id)
        if not state:
            return

        # Get course outline
        outline = state.get("course_outline")
        if not outline:
            return

        # Convert outline to proper format for both DB storage and content generation
        outline_data = outline.model_dump() if hasattr(outline, 'model_dump') else outline

        # Launch banner generation in parallel (non-blocking)
        course_title = outline_data.get("title", "")
        topic = state.get("topic", "")
        asyncio.create_task(generate_and_save_banner(course_id, user_id, course_title, topic))
        logger.info("Operation completed")

        # Initialize course content in database - CRITICAL: Pass user_id
        await pg_storage.initialize_course_content(course_id, user_id, outline_data)

        # Ensure outline is a CourseOutline Pydantic model for content generation
        # (When retrieved from DB, it comes as dict and needs to be converted back)
        if isinstance(outline, dict):
            outline = CourseOutline(**outline)

        # Build course context (base fields from final_state)
        course_context = build_course_context_from_state(state)

        # Augment with ingestion sections stored in the DB so every sub-block
        # agent can use the raw PDF text as RAG context.
        ingestion_sections = await pg_storage.get_latest_ingestion_sections_for_course(
            course_id, user_id
        )
        if ingestion_sections:
            from ingestion_experiments.context_formatter import format_ingestion_sections, format_ingestion_artifacts
            ingestion_summary_data = await pg_storage.get_latest_ingestion_summary_for_course(course_id, user_id)
            artifacts = ingestion_summary_data.get("artifacts", []) if ingestion_summary_data else []
            course_context["ingestion_summary"] = format_ingestion_sections(ingestion_sections)
            course_context["ingestion_sections"] = ingestion_sections
            course_context["ingestion_artifacts"] = artifacts
            course_context["ingestion_artifacts_text"] = format_ingestion_artifacts(artifacts)
            logger.info(
                "Injected %d ingestion sections into course_context for course_id=%s",
                len(ingestion_sections), course_id
            )

        # Generate all blocks in parallel (now async)
        result = await generate_all_blocks_parallel(
            course_id=course_id,
            outline=outline,
            course_context=course_context,
            max_workers=1  # Process one module at a time to avoid overload
        )

        # Mark content generation as complete if all blocks succeeded
        if result.get("failed", 0) == 0:
            try:
                # CRITICAL: Pass user_id for ownership
                await pg_storage.mark_course_content_complete(course_id, user_id)
            except Exception:
                pass

    except Exception:
        import traceback
        traceback.print_exc()


@app.post("/generate-content/{course_id}")
async def start_content_generation(course_id: str, background_tasks: BackgroundTasks, current_user: User = Depends(get_current_user)):
    """
    Start content generation for all blocks in a course (PROTECTED - requires authentication).

    This endpoint should be called after the course outline is complete.
    It spawns N module planning agents in parallel (one per block).

    Returns immediately - use /content-status to poll for progress.
    """
    try:
        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
        if not is_owner:
            raise HTTPException(status_code=404, detail="Session not found")

        # Validate that session exists and outline is complete
        state = await pg_storage.get_final_course_state(course_id, current_user.id)
        if not state:
            raise HTTPException(status_code=404, detail="Session not found")

        if state.get("current_stage") != "completed":
            raise HTTPException(
                status_code=400,
                detail=f"Course outline not complete. Current stage: {state.get('current_stage')}"
            )

        outline = state.get("course_outline")
        if not outline:
            raise HTTPException(status_code=400, detail="No course outline found")

        # Handle both Pydantic model and dict (from database deserialization)
        if isinstance(outline, dict):
            learning_blocks = outline.get("learning_blocks", [])
        else:
            learning_blocks = outline.learning_blocks

        # Start content generation in background - CRITICAL: Pass user_id
        background_tasks.add_task(run_content_generation_in_background, course_id, current_user.id)

        return {
            "success": True,
            "course_id": course_id,
            "message": "Content generation started",
            "total_blocks": len(learning_blocks),
            "status_url": f"/content-status/{course_id}"
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error starting content generation: {str(e)}")


@app.get("/content-status/{course_id}")
async def get_content_status(course_id: str, current_user: User = Depends(get_current_user)):
    """
    Get content generation status for a course (PROTECTED - requires authentication).

    PRIVACY: Courses are private by default. Non-owners can only access if is_public=True.

    Poll this endpoint to track progress while content is being generated.
    """
    try:
        # Check ownership status
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)

        # Get the owner's user_id (needed for database queries)
        owner_user_id = await pg_storage.get_course_owner_id(course_id)
        if not owner_user_id:
            raise HTTPException(status_code=404, detail="Course not found")

        # If not owner, check if course is public
        if not is_owner:
            is_public = await pg_storage.is_course_public(course_id)
            if not is_public:
                raise HTTPException(status_code=404, detail="Course content not found")
            # Note: Don't log here - this endpoint is polled every 5 seconds
            # Access is already logged in GET /course/{course_id} endpoint

        status = await get_generation_status(course_id, owner_user_id)

        if not status:
            raise HTTPException(status_code=404, detail="Course content not found")

        # Check if banner has been generated (query banner_image_url from database)
        from sqlalchemy import select

        from database.db_models import CourseSession
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(CourseSession.banner_image_url)
                .where(CourseSession.course_id == course_id, CourseSession.user_id == owner_user_id)
            )
            banner_url = result.scalar_one_or_none()

        # Add banner status and URL to response
        banner_ready = bool(banner_url)

        return {
            "success": True,
            "bannerReady": banner_ready,
            "bannerUrl": banner_url,  # Pass the actual URL to frontend
            **status
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting content status: {str(e)}")


@app.get("/content/{course_id}/block/{block_number}")
async def get_block_content(course_id: str, block_number: int, current_user: User = Depends(get_current_user)):
    """
    Get content for a specific block (PROTECTED - requires authentication).

    PRIVACY: Courses are private by default. Non-owners can only access if is_public=True.

    Returns the complete block content including sub-blocks and quiz.
    """
    try:
        # Check ownership status
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)

        # Get the owner's user_id (needed for database queries)
        owner_user_id = await pg_storage.get_course_owner_id(course_id)
        if not owner_user_id:
            raise HTTPException(status_code=404, detail="Course not found")

        # If not owner, check if course is public
        if not is_owner:
            is_public = await pg_storage.is_course_public(course_id)
            if not is_public:
                raise HTTPException(status_code=404, detail="Content not found")
            # Note: Don't log here - creates duplicates when navigating between blocks
            # Access is already logged in GET /course/{course_id} endpoint

        # Get block content (use owner_user_id since content is stored with owner's ID)
        block_content = await pg_storage.get_block_content(course_id, block_number, owner_user_id)

        if not block_content:
            raise HTTPException(
                status_code=404,
                detail=f"Block {block_number} not found"
            )

        # Filter to only show completed sub-blocks (for progressive loading)
        all_sub_blocks = block_content.get("sub_blocks", [])
        completed_sub_blocks = [sb for sb in all_sub_blocks if sb.get("status") == "completed"]

        # Return 404 if no sub-blocks are ready yet
        if not completed_sub_blocks:
            raise HTTPException(
                status_code=404,
                detail=f"Block {block_number} content not ready yet"
            )

        # Determine if block is still generating
        block_status = block_content.get("status", "pending")
        is_generating = block_status == "generating"

        # Return block with only completed sub-blocks
        block_content["sub_blocks"] = completed_sub_blocks

        return {
            "success": True,
            "is_owner": is_owner,
            "is_generating": is_generating,
            "block": block_content
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error retrieving block content: {str(e)}")


@app.post("/submit-quiz/{course_id}/block/{block_number}")
async def submit_quiz(course_id: str, block_number: int, request: SubmitQuizRequest, current_user: User = Depends(get_current_user)):
    """
    Submit quiz answers for a block and get scored results (PROTECTED - requires authentication).

    Args:
        course_id: Course thread ID
        block_number: Block number (1-based)
        request: Quiz answers (list of answer indices 0-3)

    Returns:
        Score, total, percentage, and detailed results with explanations
    """
    try:
        # Check ownership status
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)

        # Get the owner's user_id (needed for database queries)
        owner_user_id = await pg_storage.get_course_owner_id(course_id)
        if not owner_user_id:
            raise HTTPException(status_code=404, detail="Course not found")

        # If not owner, check if course is public
        if not is_owner:
            is_public = await pg_storage.is_course_public(course_id)
            if not is_public:
                raise HTTPException(status_code=404, detail="Course not found")
            # Note: No need to log_course_view here - already logged when viewing content

        # Score the quiz (use owner_user_id to fetch quiz data)
        # Note: Results are not saved to database for non-owners
        result = await submit_quiz_answers(
            course_id=course_id,
            block_number=block_number,
            answers=request.answers,
            user_id=owner_user_id
        )

        return result

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error submitting quiz: {str(e)}")


# ==================== COACH FEATURE ENDPOINTS ====================

class CoachRequest(BaseModel):
    course_id: str
    block_number: int
    sub_block_index: int  # 0-based
    selected_text: str
    user_question: Optional[str] = "Explain this"  # Default action


@app.post("/coach/ask")
async def coach_ask(
    request: CoachRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Get answer from AI coach for selected text.

    AUTHENTICATION: Requires authentication (same as viewing public courses).
    ACCESS: Available to course owners and users viewing public courses.
    PROVIDER/MODEL: Configured via backend environment variables.
    """
    try:
        # Get the course to verify access
        course = await pg_storage.get_course_by_id(request.course_id)
        if not course:
            raise HTTPException(status_code=404, detail="Course not found")

        # Check if user has access (owner OR course is public)
        if course.user_id != current_user.id and not course.is_public:
            raise HTTPException(status_code=403, detail="Access denied")

        # Get the sub-block content for context
        # Use course owner's ID since we've already verified access above
        block_content = await pg_storage.get_block_content(
            request.course_id,
            request.block_number,
            course.user_id
        )

        if not block_content or not block_content.get("sub_blocks"):
            raise HTTPException(status_code=404, detail="Block content not found")

        sub_blocks = block_content["sub_blocks"]
        if request.sub_block_index >= len(sub_blocks):
            raise HTTPException(status_code=404, detail="Sub-block not found")

        current_sub_block = sub_blocks[request.sub_block_index]

        # ENFORCE INPUT LIMIT on selected text only
        MAX_SELECTED_TEXT = 1200
        selected_text = request.selected_text[:MAX_SELECTED_TEXT]
        if len(request.selected_text) > MAX_SELECTED_TEXT:
            selected_text += "... [truncated]"

        # NO LIMIT on sub_block_content (as requested)
        context_content = current_sub_block["content"]

        # Build the prompt
        from prompts import COACH_PROMPT

        prompt = COACH_PROMPT.format(
            topic=course.topic or "this subject",
            sub_block_title=current_sub_block["title"],
            selected_text=selected_text,
            sub_block_content=context_content,
            user_question=request.user_question
        )

        # Use get_client() with model override
        from utils.clients import get_client

        coach_client = get_client()
        coach_model = os.getenv("COACH_MODEL", "x-ai/grok-4.1-fast")

        # Call coach LLM
        response = coach_client.call_llm(
            messages=[{"role": "user", "content": prompt}],
            model=coach_model  # Model override
        )

        # Return stable response shape
        return {
            "answer": response
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==================== PRIVACY & SHARING ENDPOINTS ====================

class TogglePrivacyRequest(BaseModel):
    is_public: bool


@app.post("/course/{course_id}/toggle-privacy")
async def toggle_course_privacy(
    course_id: str,
    request: TogglePrivacyRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Toggle course privacy setting (PROTECTED - owner only).

    Set is_public=True to make course shareable.
    Set is_public=False to make course private (only owner can access).
    """
    try:
        success = await pg_storage.toggle_course_privacy(
            course_id,
            current_user.id,
            request.is_public
        )

        if not success:
            raise HTTPException(
                status_code=404,
                detail="Course not found or you don't have permission"
            )

        return {
            "success": True,
            "is_public": request.is_public,
            "message": f"Course is now {'public' if request.is_public else 'private'}"
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error updating privacy: {str(e)}")


# ============================================================================
# CODING EXERCISE ENDPOINTS
# ============================================================================

@app.post("/exercise/generate/{course_id}/block/{block_number}")
async def generate_exercise(
    course_id: str,
    block_number: int,
    current_user: User = Depends(get_current_user)
):
    """
    Generate a coding exercise for a specific block on-demand.
    Uses Grok via OpenRouter to generate the exercise based on block content.
    """
    try:
        # Verify course ownership
        if not await pg_storage.verify_course_ownership(course_id, current_user.id):
            raise HTTPException(status_code=403, detail="Not authorized to access this course")

        # Check if this is a technical course (only technical courses should have exercises)
        course = await pg_storage.get_course_by_id(course_id)
        if not course:
            raise HTTPException(status_code=404, detail="Course not found")

        is_technical = getattr(course, "is_technical", False)
        if not is_technical:
            raise HTTPException(
                status_code=400,
                detail="Coding exercises are only available for programming/coding courses"
            )

        # Check if exercise already exists
        existing_exercise = await pg_storage.get_coding_exercise(course_id, block_number, current_user.id)
        if existing_exercise:
            return {
                "success": True,
                "exercise": existing_exercise,
                "message": "Exercise already exists"
            }

        # Get block content
        block_data = await pg_storage.get_block_content(course_id, block_number, current_user.id)
        if not block_data:
            raise HTTPException(status_code=404, detail="Block not found")

        # Prepare block content for the prompt
        sub_blocks_text = "\n".join([
            f"{sb['sub_block_number']}. {sb['title']}"
            for sb in block_data.get("sub_blocks", [])
        ])

        block_content_text = "\n\n".join([
            f"## {sb['title']}\n{sb['content']}"
            for sb in block_data.get("sub_blocks", [])
        ])

        # Import prompts and client
        from prompts import EXERCISE_GENERATION_PROMPT
        from utils.clients import OpenRouterClient

        # Create OpenRouter client (using same config as coach)
        coach_model = os.getenv("COACH_MODEL", "x-ai/grok-beta")
        openrouter_client = OpenRouterClient(
            api_key=os.getenv("OPENROUTER_API_KEY"),
            default_model=coach_model
        )

        # Format the prompt
        prompt = EXERCISE_GENERATION_PROMPT.format(
            block_number=block_number,
            block_title=block_data.get("title", ""),
            sub_blocks=sub_blocks_text,
            block_content=block_content_text
        )

        # Call Grok to generate exercise with timeout
        messages = [{"role": "user", "content": prompt}]

        try:
            import asyncio

            exercise_response = await asyncio.wait_for(
                asyncio.to_thread(
                    openrouter_client.call_structured,
                    messages=messages,
                    schema=CodingExercise
                ),
                timeout=60.0
            )

        except asyncio.TimeoutError:
            raise HTTPException(
                status_code=504,
                detail="Exercise generation timed out. Please try again."
            )

        # Save exercise to database
        exercise_data = {
            "problem_description": exercise_response.problem_description,
            "starter_code": exercise_response.starter_code,
            "language": exercise_response.language
        }

        success = await pg_storage.save_coding_exercise(course_id, block_number, exercise_data)
        if not success:
            raise HTTPException(status_code=500, detail="Failed to save exercise")

        return {
            "success": True,
            "exercise": {
                "block_number": block_number,
                "problem_description": exercise_response.problem_description,
                "starter_code": exercise_response.starter_code,
                "language": exercise_response.language
            },
            "message": "Exercise generated successfully"
        }

    except HTTPException:
        raise
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="Exercise generation timed out")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generating exercise: {str(e)}")


@app.get("/exercise/{course_id}/block/{block_number}")
async def get_exercise(
    course_id: str,
    block_number: int,
    current_user: User = Depends(get_current_user)
):
    """
    Retrieve a coding exercise for a specific block.
    """
    try:
        exercise = await pg_storage.get_coding_exercise(course_id, block_number, current_user.id)

        if not exercise:
            raise HTTPException(status_code=404, detail="Exercise not found")

        return {
            "success": True,
            "exercise": exercise
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error retrieving exercise: {str(e)}")


@app.post("/exercise/evaluate/{course_id}/block/{block_number}")
async def evaluate_code(
    course_id: str,
    block_number: int,
    submission: CodeSubmission,
    current_user: User = Depends(get_current_user)
):
    """
    Evaluate student's submitted code using Grok.
    Returns feedback, strengths, and improvements.
    """
    try:
        # Verify course ownership
        if not await pg_storage.verify_course_ownership(course_id, current_user.id):
            raise HTTPException(status_code=403, detail="Not authorized to access this course")

        # Get the exercise
        exercise = await pg_storage.get_coding_exercise(course_id, block_number, current_user.id)
        if not exercise:
            raise HTTPException(status_code=404, detail="Exercise not found. Generate it first.")

        # Import prompts and client
        from prompts import CODE_EVALUATION_PROMPT
        from utils.clients import OpenRouterClient

        # Create OpenRouter client
        openrouter_client = OpenRouterClient(
            api_key=os.getenv("OPENROUTER_API_KEY"),
            default_model=os.getenv("COACH_MODEL", "x-ai/grok-4.1-fast")
        )

        # Format the evaluation prompt
        prompt = CODE_EVALUATION_PROMPT.format(
            problem_description=exercise["problem_description"],
            student_code=submission.code
        )

        # Call Grok to evaluate code
        messages = [{"role": "user", "content": prompt}]
        evaluation_response = openrouter_client.call_structured(
            messages=messages,
            schema=CodeEvaluation
        )

        return {
            "success": True,
            "evaluation": {
                "is_correct": evaluation_response.is_correct,
                "guidance": evaluation_response.guidance
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error evaluating code: {str(e)}")


# ============================================================================
# CONTENT EDITING ENDPOINTS
# ============================================================================

from fastapi import File, UploadFile

from models.content_models import AttachmentUploadResponse, EditSubBlockRequest
from utils.file_storage import FileStorageService

# Initialize file storage service (uses Cloudinary)
file_storage = FileStorageService()


@app.put("/content/{course_id}/block/{block_number}/sub-block/{sub_block_index}/edit")
async def edit_sub_block_content(
    course_id: str,
    block_number: int,
    sub_block_index: int,
    request: EditSubBlockRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Edit sub-block content manually or via AI prompt.
    Only course owners can edit.

    Args:
        course_id: Course identifier
        block_number: Block number (1-based)
        sub_block_index: Sub-block index (0-based)
        request: Edit request (manual or prompt-based)

    Returns:
        Updated content and success message
    """
    try:
        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
        if not is_owner:
            raise HTTPException(status_code=403, detail="Only course owners can edit content")

        # Get current sub-block content
        block_content = await pg_storage.get_block_content(course_id, block_number, current_user.id)
        if not block_content or sub_block_index >= len(block_content["sub_blocks"]):
            raise HTTPException(status_code=404, detail="Sub-block not found")

        current_sub_block = block_content["sub_blocks"][sub_block_index]

        # Process edit based on type
        if request.edit_type == "manual":
            # Direct replacement
            updated_content = request.content

        elif request.edit_type == "prompt":
            # Use LLM to edit content
            from prompts import EDIT_SUBBLOCK_CONTENT_PROMPT
            from utils.clients import create_claude_client

            claude_client = create_claude_client(
                api_key=os.getenv("ANTHROPIC_API_KEY")
            )

            prompt = EDIT_SUBBLOCK_CONTENT_PROMPT.format(
                current_content=current_sub_block["content"],
                edit_instructions=request.prompt,
                sub_block_title=current_sub_block["title"]
            )

            messages = [{"role": "user", "content": prompt}]
            updated_content = claude_client.call_llm(messages)

        # Update in database
        success = await pg_storage.update_sub_block_content(
            course_id=course_id,
            block_number=block_number,
            sub_block_index=sub_block_index,
            updated_content=updated_content,
            user_id=current_user.id
        )

        if not success:
            raise HTTPException(status_code=500, detail="Failed to update content")

        return {
            "success": True,
            "updated_content": updated_content,
            "message": "Content updated successfully"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Exception in /content/edit: %s", str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error editing content: {str(e)}")


@app.post("/content/{course_id}/block/{block_number}/sub-block/{sub_block_index}/upload")
async def upload_attachment(
    course_id: str,
    block_number: int,
    sub_block_index: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user)
):
    """
    Upload an attachment (image/video/audio) for a sub-block.
    Returns attachment metadata and markdown snippet.

    Args:
        course_id: Course identifier
        block_number: Block number (1-based)
        sub_block_index: Sub-block index (0-based)
        file: Uploaded file

    Returns:
        Attachment metadata and markdown snippet
    """
    try:
        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
        if not is_owner:
            raise HTTPException(status_code=403, detail="Only course owners can upload attachments")

        # Validate file type and size
        allowed_types = {
            "image": ["image/jpeg", "image/png", "image/gif", "image/webp"],
            "video": ["video/mp4", "video/webm", "video/quicktime"],
            "audio": ["audio/mpeg", "audio/wav", "audio/ogg", "audio/mp3"]
        }

        file_type = None
        for category, mimes in allowed_types.items():
            if file.content_type in mimes:
                file_type = category
                break

        if not file_type:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type: {file.content_type}"
            )

        # Check file size
        max_sizes = {
            "image": 10 * 1024 * 1024,
            "video": 100 * 1024 * 1024,
            "audio": 50 * 1024 * 1024
        }

        # Get file size
        file.file.seek(0, 2)  # Seek to end
        file_size = file.file.tell()
        file.file.seek(0)  # Reset to beginning

        if file_size > max_sizes[file_type]:
            raise HTTPException(
                status_code=400,
                detail=f"File too large. Max size for {file_type}: {max_sizes[file_type] / (1024*1024):.0f}MB"
            )

        # Upload file
        attachment = await file_storage.upload_file(
            file=file,
            course_id=course_id,
            block_number=block_number,
            sub_block_index=sub_block_index,
            file_type=file_type,
            user_id=current_user.id
        )

        # Save metadata to database
        attachment_dict = attachment.model_dump()
        await pg_storage.save_attachment(
            course_id=course_id,
            block_number=block_number,
            sub_block_index=sub_block_index,
            attachment=attachment_dict,
            user_id=current_user.id
        )

        # Generate markdown snippet
        if file_type == "image":
            markdown_snippet = f"![{attachment.original_filename}]({attachment.storage_url})"
        elif file_type == "video":
            markdown_snippet = f'<video controls src="{attachment.storage_url}" width="100%"></video>'
        elif file_type == "audio":
            markdown_snippet = f'<audio controls src="{attachment.storage_url}"></audio>'

        return AttachmentUploadResponse(
            success=True,
            attachment=attachment,
            markdown_snippet=markdown_snippet
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Exception in /content/upload: %s", str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error uploading file: {str(e)}")


@app.get("/content/{course_id}/attachments")
async def list_attachments(
    course_id: str,
    block_number: Optional[int] = None,
    sub_block_index: Optional[int] = None,
    current_user: User = Depends(get_current_user)
):
    """
    List all attachments for a course, optionally filtered by block/sub-block.
    Accessible by course owner or viewers of public courses.
    """
    try:
        # Check ownership
        is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)

        # If not owner, check if course is public
        if not is_owner:
            is_public = await pg_storage.is_course_public(course_id)
            if not is_public:
                raise HTTPException(status_code=403, detail="Access denied")

        attachments = await pg_storage.get_attachments(
            course_id=course_id,
            block_number=block_number,
            sub_block_index=sub_block_index
        )

        return {
            "success": True,
            "attachments": attachments
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error listing attachments: {str(e)}")


@app.delete("/attachment/{attachment_id}")
async def delete_attachment(
    attachment_id: str,
    current_user: User = Depends(get_current_user)
):
    """
    Delete an attachment.
    Only the course owner can delete attachments.
    """
    try:
        # Get attachment metadata
        attachment = await pg_storage.get_attachment_by_id(attachment_id)
        if not attachment:
            raise HTTPException(status_code=404, detail="Attachment not found")

        # Verify ownership
        is_owner = await pg_storage.verify_course_ownership(
            attachment["course_id"],
            current_user.id
        )
        if not is_owner:
            raise HTTPException(status_code=403, detail="Only course owners can delete attachments")

        # Delete file from storage
        await file_storage.delete_file(attachment["storage_path"])

        # Delete from database
        await pg_storage.delete_attachment(attachment_id)

        return {
            "success": True,
            "message": "Attachment deleted successfully"
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error deleting attachment: {str(e)}")


# Note: File uploads now use Cloudinary cloud storage.
# No local static file serving needed.


# ============================================================================
# INGESTION ENDPOINTS (EXPERIMENTAL)
# ============================================================================

@app.post("/course/draft")
async def create_draft_endpoint(
    request: CreateDraftRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Create a draft course (for attaching ingestion documents before scoping).
    """
    try:
        draft = await pg_storage.create_course_draft(
            current_user.id,
            request.user_request
        )
        return {"success": True, "draft": draft}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error creating draft: {str(e)}")


@app.post("/course/{course_id}/ingestion/start", response_model=IngestionSessionResponse)
async def start_ingestion(
    course_id: str,
    current_user: User = Depends(get_current_user)
):
    """
    Create a new ingestion session for a course.
    """
    is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
    if not is_owner:
        raise HTTPException(status_code=403, detail="Only course owners can start ingestion")

    session = await start_ingestion_session(course_id, current_user.id)
    return {"success": True, "session": session}


@app.post("/course/{course_id}/ingestion/{ingestion_session_id}/documents", response_model=IngestionDocumentResponse)
async def upload_ingestion_pdf(
    course_id: str,
    ingestion_session_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user)
):
    """
    Upload a PDF document for ingestion.
    """
    is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
    if not is_owner:
        raise HTTPException(status_code=403, detail="Only course owners can upload ingestion documents")

    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {file.content_type}")

    session = await get_ingestion_session(ingestion_session_id, current_user.id)
    if not session or session["course_id"] != course_id:
        raise HTTPException(status_code=404, detail="Ingestion session not found")

    document = await upload_ingestion_document(
        file=file,
        course_id=course_id,
        ingestion_session_id=ingestion_session_id,
        user_id=current_user.id
    )

    return {"success": True, "document": document}


@app.post("/course/{course_id}/ingestion/{ingestion_session_id}/url")
async def add_ingestion_url(
    course_id: str,
    ingestion_session_id: str,
    request: AddUrlRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Add a web URL or YouTube link to an ingestion session.
    The URL will be fetched and extracted during the /process step.
    """
    import re as _re
    from ingestion_experiments.url_extractor import is_youtube_url

    is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
    if not is_owner:
        raise HTTPException(status_code=403, detail="Only course owners can add ingestion URLs")

    session = await get_ingestion_session(ingestion_session_id, current_user.id)
    if not session or session["course_id"] != course_id:
        raise HTTPException(status_code=404, detail="Ingestion session not found")

    url = request.url.strip()
    if not _re.match(r"^https?://", url, _re.IGNORECASE):
        raise HTTPException(status_code=400, detail="URL must start with http:// or https://")

    mime_type = "text/youtube" if is_youtube_url(url) else "text/url"

    doc_data = {
        "ingestion_session_id": ingestion_session_id,
        "filename": url[:490],
        "original_filename": url,
        "storage_path": url,
        "storage_url": url,
        "mime_type": mime_type,
        "size_bytes": 0,
    }
    document = await pg_storage.create_ingestion_document(ingestion_session_id, doc_data)
    return {"success": True, "document": document}


@app.get("/course/{course_id}/ingestion/{ingestion_session_id}")
async def get_ingestion_session_status(
    course_id: str,
    ingestion_session_id: str,
    current_user: User = Depends(get_current_user)
):
    """Get ingestion session and documents."""
    session = await get_ingestion_session(ingestion_session_id, current_user.id)
    if not session or session["course_id"] != course_id:
        raise HTTPException(status_code=404, detail="Ingestion session not found")

    documents = await list_ingestion_documents(ingestion_session_id, current_user.id)
    return {"success": True, "session": session, "documents": documents}


@app.post("/course/{course_id}/ingestion/{ingestion_session_id}/process")
async def process_ingestion(
    course_id: str,
    ingestion_session_id: str,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user)
):
    """
    Process ingestion session (extract + summarize + artifacts).
    """
    is_owner = await pg_storage.verify_course_ownership(course_id, current_user.id)
    if not is_owner:
        raise HTTPException(status_code=403, detail="Only course owners can process ingestion")

    session = await get_ingestion_session(ingestion_session_id, current_user.id)
    if not session or session["course_id"] != course_id:
        raise HTTPException(status_code=404, detail="Ingestion session not found")

    if session.get("status") == "processing":
        raise HTTPException(status_code=400, detail="Ingestion session already processing")

    background_tasks.add_task(
        process_ingestion_session,
        course_id,
        ingestion_session_id,
        current_user.id
    )

    return {"success": True, "message": "Ingestion processing started"}


# ===== ACTIVITY EVALUATION ENDPOINT =====

class ActivityEvaluationRequest(BaseModel):
    """Request model for activity evaluation."""
    activity_type: str  # 'reflection', 'quiz', 'simulation', 'practical'
    activity_prompt: str  # The original activity question/task
    user_response: str  # The user's text response
    context: Optional[str] = None  # Additional context (module/course info)

class ActivityEvaluationResponse(BaseModel):
    """Response model for activity evaluation."""
    score: int  # 0-100
    rating: str  # 'excellent', 'good', 'satisfactory', 'needs_improvement'
    feedback: str  # Detailed feedback
    strengths: List[str]  # What the user did well
    areas_for_improvement: List[str]  # Where they can improve
    suggested_answer: Optional[str] = None  # Model answer/guidance

@app.post("/activity/evaluate", response_model=ActivityEvaluationResponse)
async def evaluate_activity_response(
    request: ActivityEvaluationRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Evaluate a user's response to an activity (reflection, quiz, simulation).
    Uses LLM to assess the quality and provide feedback.
    """
    from utils.clients import get_client
    
    try:
        client = get_client()
        
        # Build evaluation prompt
        evaluation_prompt = f"""You are an expert educational evaluator. Evaluate the student's response to the following activity.

ACTIVITY TYPE: {request.activity_type.upper()}

ACTIVITY PROMPT:
{request.activity_prompt}

{f"CONTEXT: {request.context}" if request.context else ""}

STUDENT'S RESPONSE:
{request.user_response}

Evaluate the response based on:
1. Understanding - Does the student demonstrate understanding of the concept?
2. Depth - Is the response thoughtful and well-reasoned?
3. Relevance - Does it address the prompt directly?
4. Clarity - Is the response clearly communicated?

Provide your evaluation as a JSON object with the following structure:
{{
    "score": <number 0-100>,
    "rating": "<excellent|good|satisfactory|needs_improvement>",
    "feedback": "<2-3 sentence overall assessment>",
    "strengths": ["<strength 1>", "<strength 2>"],
    "areas_for_improvement": ["<area 1>", "<area 2>"],
    "suggested_answer": "<brief model answer or guidance, optional>"
}}

Be encouraging but honest. A score of 70+ is passing."""

        messages = [
            {"role": "system", "content": "You are an expert educational evaluator. Always respond with valid JSON."},
            {"role": "user", "content": evaluation_prompt}
        ]

        # Call LLM for evaluation
        response = client.call_llm(
            messages=messages,
            model="anthropic/claude-haiku-4.5",
            response_format={"type": "json_object"}
        )
        
        # Parse the response
        import json
        try:
            result = json.loads(response)
        except json.JSONDecodeError:
            # Fallback if JSON parsing fails
            result = {
                "score": 70,
                "rating": "satisfactory",
                "feedback": "Your response shows effort. Keep exploring and refining your understanding.",
                "strengths": ["Attempted the activity"],
                "areas_for_improvement": ["Could provide more detail"],
                "suggested_answer": None
            }
        
        return ActivityEvaluationResponse(
            score=result.get("score", 70),
            rating=result.get("rating", "satisfactory"),
            feedback=result.get("feedback", "Response received."),
            strengths=result.get("strengths", []),
            areas_for_improvement=result.get("areas_for_improvement", []),
            suggested_answer=result.get("suggested_answer")
        )
        
    except Exception as e:
        # Log error but return a graceful response
        logger.error("Activity evaluation error: %s", e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to evaluate response. Please try again."
        )


# Run the application
if __name__ == "__main__":
    uvicorn.run(
        "app:app",
        host="0.0.0.0",
        port=8000,
        reload=False,  # Remove in production
        log_level="info",
        access_log=False  # Disable access logs (GET/POST request logs)
    )