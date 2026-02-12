# database.py

"""
Async PostgreSQL connection configuration.
Database schema is managed exclusively by Alembic migrations.
"""

import os

from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

load_dotenv()

# Database URL from environment
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://user:password@localhost:5432/course_generator"
)

# Create async engine with connection pooling
engine = create_async_engine(
    DATABASE_URL,
    pool_size=10,              # Base connection pool size
    max_overflow=20,           # Additional connections under load
    pool_pre_ping=True,        # Verify connections before using
    pool_recycle=3600,         # Recycle connections after 1 hour
    echo=False,                # Set to True for SQL query logging
    isolation_level="READ COMMITTED"  # Default isolation level
)

# Create async session factory
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,    # Don't expire objects after commit
    autocommit=False,
    autoflush=False
)

# Base class for ORM models
Base = declarative_base()

# Dependency for FastAPI
async def get_db():
    """
    FastAPI dependency for database sessions.
    Usage: async def endpoint(db: AsyncSession = Depends(get_db))
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()

# NOTE: Database schema creation is managed by Alembic migrations
# DO NOT use Base.metadata.create_all() in production
# Always run: alembic upgrade head
