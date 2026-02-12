import asyncio

# CRITICAL: Import db_models to register all SQLAlchemy models with Base
from . import (
    db_models,  # noqa: F401 - This registers User, CourseSession, LearningBlock, SubBlockContent, QuizQuestion
)
from .database import Base, engine


async def init_db():
    """
    Create database tables if they don't exist.
    Safe to run multiple times - won't drop existing tables.
    """
    async with engine.begin() as conn:
        print("📝 Creating database tables (if they don't exist)...")
        await conn.run_sync(Base.metadata.create_all)
        print("✅ Database tables ready")

if __name__ == "__main__":
    asyncio.run(init_db())
