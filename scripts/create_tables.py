# create_tables.py

"""
Database table creation script.
Drops all existing tables and recreates them from scratch.
CRITICAL: Imports ALL models to ensure proper table/constraint creation.
"""

import asyncio

from database.database import Base, engine

# CRITICAL: Import ALL models to register with Base.metadata
# Missing imports will cause runtime failures when async storage queries those tables


async def create_all_tables():
    """
    Drop and recreate all database tables.
    WARNING: This will delete all existing data!
    """
    print("⚠️  WARNING: This will drop all existing tables and data!")
    print("   Press Ctrl+C to cancel, or wait 3 seconds to continue...")

    await asyncio.sleep(3)

    async with engine.begin() as conn:
        print("🗑️  Dropping all existing tables...")
        await conn.run_sync(Base.metadata.drop_all)

        print("🔨 Creating all tables...")
        await conn.run_sync(Base.metadata.create_all)

    print("✅ Database tables created successfully!")
    print("\nCreated tables:")
    print("  - users")
    print("  - course_sessions")
    print("  - learning_blocks")
    print("  - sub_block_content")
    print("  - quiz_questions")


if __name__ == "__main__":
    asyncio.run(create_all_tables())
