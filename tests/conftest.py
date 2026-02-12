import asyncio
import os
from typing import AsyncGenerator, Generator
from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from app import app

# Set test environment
os.environ["TESTING"] = "true"
os.environ["JWT_SECRET_KEY"] = "super-secret-test-key"
os.environ["DATABASE_URL"] = "postgresql://user:pass@localhost/dbname" # Dummy URL to satisfy init

@pytest.fixture(scope="session")
def event_loop() -> Generator:
    """Create an instance of the default event loop for each test session."""
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()

@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    """
    Make a 'client' fixture available to test cases.
    Using ASGITransport is the modern way to test FastAPI apps with httpx.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

@pytest.fixture
def mock_db_session(mocker):
    """
    Mock the database session to prevent actual DB writes during smoke tests.
    """
    mock_session = MagicMock()
    mocker.patch("database.database.AsyncSessionLocal", return_value=mock_session)
    return mock_session
