# auth.py

"""
Authentication utilities for Google OAuth and JWT token management.
Handles Google ID token verification and JWT generation/validation.
"""

import os
import secrets
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from google.auth.transport import requests
from google.oauth2 import id_token
from jose import JWTError, jwt
from sqlalchemy import delete, select

from database.database import AsyncSessionLocal
from database.db_models import EmailVerificationToken, User
from utils.email_validator import is_corporate_email

# Security configuration
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
JWT_EXPIRY_DAYS = int(os.getenv("JWT_EXPIRY_DAYS", "7"))
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")

# HTTPBearer for JWT authentication
security = HTTPBearer()


# ============================================================================
# GOOGLE ID TOKEN VERIFICATION
# ============================================================================

async def verify_google_token(token: str) -> dict:
    """
    Verify Google ID token and extract user information.

    Args:
        token: Google ID token from frontend

    Returns:
        Dictionary with user info: {google_id, email, name, picture}

    Raises:
        HTTPException: If token is invalid or verification fails
    """
    try:
        # Verify the token signature and claims
        # Add clock_skew_in_seconds to handle minor time differences
        idinfo = id_token.verify_oauth2_token(
            token,
            requests.Request(),
            GOOGLE_CLIENT_ID,
            clock_skew_in_seconds=10  # Allow 10 seconds of clock skew
        )

        # Verify issuer
        if idinfo['iss'] not in ['accounts.google.com', 'https://accounts.google.com']:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token issuer"
            )

        # Verify audience
        if idinfo['aud'] != GOOGLE_CLIENT_ID:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token audience"
            )

        # Extract user information
        return {
            "google_id": idinfo['sub'],
            "email": idinfo['email'],
            "name": idinfo.get('name', idinfo['email'].split('@')[0]),
            "picture": idinfo.get('picture')
        }

    except ValueError as e:
        # Invalid token
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid Google token: {str(e)}"
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Token verification failed: {str(e)}"
        )


# ============================================================================
# ROLE ASSIGNMENT
# ============================================================================

def determine_user_role(email: str, auth_provider: str) -> str:
    """
    Determine user role based on email and auth provider.
    - Email auth (magic link) → always 'creator' (corporate emails only)
    - Google auth with corporate email → 'creator'
    - Google auth with public email (gmail, etc.) → 'consumer'
    """
    if auth_provider == "email":
        # Email auth only allows corporate emails (validated at request time)
        return "creator"

    if auth_provider == "google":
        if is_corporate_email(email):
            return "creator"
        else:
            return "consumer"

    # Default fallback
    return "consumer"


# ============================================================================
# MAGIC LINK TOKEN MANAGEMENT
# ============================================================================

def generate_verification_token() -> str:
    """Generate secure random token for email verification"""
    return secrets.token_urlsafe(32)


async def create_verification_token(email: str, ip_address: str) -> str:
    """Create and store verification token (no expiry). Only one token per email."""
    token = generate_verification_token()
    expires_at = datetime.utcnow() + timedelta(days=365 * 10)  # Effectively no expiry

    async with AsyncSessionLocal() as db:
        # Delete any existing tokens for this email (one token per email)
        await db.execute(
            delete(EmailVerificationToken)
            .where(EmailVerificationToken.email == email)
        )

        # Create new token
        verification = EmailVerificationToken(
            email=email,
            token=token,
            expires_at=expires_at,
            ip_address=ip_address
        )
        db.add(verification)
        await db.commit()

    return token


async def verify_magic_link_token(token: str) -> str:
    """Verify token and return email if valid. Allows duplicate requests for same token."""
    async with AsyncSessionLocal() as db:
        # First try to find unused token
        result = await db.execute(
            select(EmailVerificationToken)
            .where(
                EmailVerificationToken.token == token,
                EmailVerificationToken.used_at.is_(None)
            )
        )
        verification = result.scalar_one_or_none()

        if verification:
            # Mark as used
            verification.used_at = datetime.utcnow()
            await db.commit()
            return verification.email

        # Token not found or already used - check if it exists (already used)
        result = await db.execute(
            select(EmailVerificationToken)
            .where(EmailVerificationToken.token == token)
        )
        used_verification = result.scalar_one_or_none()

        if used_verification:
            # Token was already used - allow re-login with same email
            return used_verification.email

        # Token doesn't exist at all
        raise HTTPException(
            status_code=400,
            detail="This magic link is invalid. Please request a new one."
        )


# ============================================================================
# USER MANAGEMENT
# ============================================================================

async def get_or_create_user_google(google_id: str, email: str, name: str, picture: Optional[str]) -> User:
    """
    Get or create user from Google auth.
    IMPORTANT: Lookup by email first to unify accounts across auth providers.

    Args:
        google_id: Google user ID (sub claim)
        email: User email
        name: User display name
        picture: User profile picture URL

    Returns:
        User object
    """
    async with AsyncSessionLocal() as db:
        try:
            email_lower = email.lower().strip()

            # STEP 1: Look up by email (not google_id) to find existing account
            result = await db.execute(
                select(User).where(User.email == email_lower)
            )
            user = result.scalar_one_or_none()

            # Determine role
            role = determine_user_role(email_lower, "google")

            if user:
                # EXISTING USER: Update and add 'google' to auth_providers
                user.last_login = datetime.utcnow()
                user.name = name
                user.picture = picture
                user.role = role
                user.email_verified = True

                # Add 'google' to auth_providers if not already there
                if 'google' not in user.auth_providers:
                    user.auth_providers = user.auth_providers + ['google']

                # Set google_id if not set
                if not user.google_id:
                    user.google_id = google_id

                await db.commit()
                await db.refresh(user)
                return user

            # NEW USER: Create with google auth
            user = User(
                google_id=google_id,
                email=email_lower,
                name=name,
                picture=picture,
                auth_providers=['google'],
                role=role,
                email_verified=True,
                created_at=datetime.utcnow(),
                last_login=datetime.utcnow()
            )
            db.add(user)
            await db.commit()
            await db.refresh(user)
            return user

        except HTTPException:
            raise
        except Exception:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to create or update user"
            )


async def get_or_create_user_email(email: str) -> User:
    """
    Get or create user from email authentication (magic link).
    IMPORTANT: Lookup by email to unify accounts across auth providers.

    Args:
        email: User email

    Returns:
        User object
    """
    async with AsyncSessionLocal() as db:
        try:
            email_lower = email.lower().strip()

            # STEP 1: Look up by email to find existing account
            result = await db.execute(
                select(User).where(User.email == email_lower)
            )
            user = result.scalar_one_or_none()

            # Determine role using central role logic
            role = determine_user_role(email_lower, "email")

            if user:
                # EXISTING USER: Update and add 'email' to auth_providers
                user.last_login = datetime.utcnow()
                user.email_verified = True
                user.role = role  # Update role on each login (consistent with Google auth)

                # Add 'email' to auth_providers if not already there
                if 'email' not in user.auth_providers:
                    user.auth_providers = user.auth_providers + ['email']

                await db.commit()
                await db.refresh(user)
                return user

            # NEW USER: Create with email auth
            # Extract name from email (before @)
            name = email_lower.split('@')[0].replace('.', ' ').title()

            user = User(
                google_id=None,
                email=email_lower,
                name=name,
                picture=None,
                auth_providers=['email'],
                role=role,
                email_verified=True,
                created_at=datetime.utcnow(),
                last_login=datetime.utcnow()
            )
            db.add(user)
            await db.commit()
            await db.refresh(user)
            return user

        except HTTPException:
            raise
        except Exception:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to create or update user"
            )


async def get_user_by_id(user_id: int) -> Optional[User]:
    """
    Get user by internal user ID.

    Args:
        user_id: Internal user ID

    Returns:
        User object or None
    """
    async with AsyncSessionLocal() as db:
        try:
            result = await db.execute(
                select(User).where(User.id == user_id)
            )
            return result.scalar_one_or_none()
        except Exception:
            return None


# ============================================================================
# JWT UTILITIES
# ============================================================================

def create_jwt_token(user_id: int) -> str:
    """
    Generate JWT token containing only user_id (no PII).

    Args:
        user_id: Internal user ID

    Returns:
        JWT token string
    """
    if not JWT_SECRET_KEY:
        raise ValueError("JWT_SECRET_KEY environment variable not set")

    expiry = datetime.utcnow() + timedelta(days=JWT_EXPIRY_DAYS)

    payload = {
        "user_id": user_id,
        "exp": expiry
    }

    token = jwt.encode(payload, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)
    return token


def decode_jwt_token(token: str) -> dict:
    """
    Decode and verify JWT token.

    Args:
        token: JWT token string

    Returns:
        Decoded payload with user_id

    Raises:
        HTTPException: If token is invalid or expired
    """
    if not JWT_SECRET_KEY:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Server configuration error"
        )

    try:
        payload = jwt.decode(token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
        return payload
    except JWTError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired token: {str(e)}"
        )


# ============================================================================
# FASTAPI DEPENDENCIES
# ============================================================================

async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security)
) -> User:
    """
    FastAPI dependency to extract and validate current user from JWT.

    Args:
        credentials: HTTP Bearer token from Authorization header

    Returns:
        User object

    Raises:
        HTTPException: If token is invalid or user not found
    """
    try:
        # Decode JWT
        payload = decode_jwt_token(credentials.credentials)
        user_id = payload.get("user_id")

        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token payload"
            )

        # Fetch user from database
        user = await get_user_by_id(user_id)

        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found"
            )

        return user

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Authentication failed: {str(e)}"
        )


# ============================================================================
# OPTIONAL DEPENDENCY (allows routes to work with or without auth)
# ============================================================================

async def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(HTTPBearer(auto_error=False))
) -> Optional[User]:
    """
    Optional authentication - returns None if no token provided.
    Useful for routes that work differently for authenticated vs anonymous users.

    Args:
        credentials: Optional HTTP Bearer token

    Returns:
        User object or None
    """
    if credentials is None:
        return None

    try:
        return await get_current_user(credentials)
    except HTTPException:
        return None
