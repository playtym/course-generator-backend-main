from datetime import datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import delete, select

from database.database import AsyncSessionLocal
from database.db_models import MagicLinkRateLimit

MAX_REQUESTS_PER_HOUR = 3
RATE_LIMIT_WINDOW_MINUTES = 60

async def check_magic_link_rate_limit(email: str) -> tuple[bool, int]:
    """
    Check if email has exceeded rate limit for magic link requests.
    Returns (allowed, remaining_requests)
    Raises HTTPException if rate limit exceeded.
    """
    async with AsyncSessionLocal() as db:
        now = datetime.utcnow()
        window_start = now - timedelta(minutes=RATE_LIMIT_WINDOW_MINUTES)

        # Get or create rate limit record
        result = await db.execute(
            select(MagicLinkRateLimit).where(
                MagicLinkRateLimit.email == email,
                MagicLinkRateLimit.window_start >= window_start
            )
        )
        rate_limit = result.scalar_one_or_none()

        if not rate_limit:
            # Create new rate limit record
            rate_limit = MagicLinkRateLimit(
                email=email,
                request_count=1,
                window_start=now
            )
            db.add(rate_limit)
            await db.commit()
            return True, MAX_REQUESTS_PER_HOUR - 1

        # Check if limit exceeded
        if rate_limit.request_count >= MAX_REQUESTS_PER_HOUR:
            # Calculate time until reset
            reset_time = rate_limit.window_start + timedelta(minutes=RATE_LIMIT_WINDOW_MINUTES)
            minutes_remaining = int((reset_time - now).total_seconds() / 60)

            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many magic link requests. Please try again in {minutes_remaining} minutes."
            )

        # Increment counter
        rate_limit.request_count += 1
        await db.commit()

        remaining = MAX_REQUESTS_PER_HOUR - rate_limit.request_count
        return True, remaining

async def cleanup_old_magic_link_rate_limits():
    """
    Clean up rate limit records older than 24 hours.
    Should be run as a background task or cron job.
    """
    async with AsyncSessionLocal() as db:
        cutoff = datetime.utcnow() - timedelta(hours=24)
        await db.execute(
            delete(MagicLinkRateLimit).where(
                MagicLinkRateLimit.window_start < cutoff
            )
        )
        await db.commit()
