import pytest
from httpx import AsyncClient


# Simple health check smoke test
@pytest.mark.asyncio
async def test_root_endpoint(client: AsyncClient):
    """Test that the API is reachable (root endpoint often 404s or returns generic msg, but shouldn't 500)"""
    response = await client.get("/")
    # Depending on app.py, this might be 404 or 200.
    # Accepting either as success that the *server* is running and routing.
    assert response.status_code in [200, 404], f"Unexpected status code: {response.status_code}"

@pytest.mark.asyncio
async def test_cors_headers(client: AsyncClient):
    """Test that CORS headers are present (Options request)"""
    response = await client.options("/", headers={
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "GET"
    })
    # If CORS is set up, we should usually get a 200 OK for OPTIONS
    assert response.status_code == 200
    assert "access-control-allow-origin" in response.headers
