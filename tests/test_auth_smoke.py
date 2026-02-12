import pytest
from httpx import AsyncClient
from unittest.mock import patch, MagicMock, AsyncMock
from datetime import datetime

# Smoke tests for Auth routes (Login)

@pytest.mark.asyncio
async def test_google_login_flow(client: AsyncClient):
    """
    Test the Google Login endpoint with mocked internals.
    """
    
    # Mock data
    mock_token = "fake-google-token"
    mock_user_data = {
        "google_id": "123",
        "email": "test@example.com", 
        "name": "Test User",
        "picture": "http://pic.com"
    }
    
    # Patch internals
    with patch("app.verify_google_token", new_callable=AsyncMock) as mock_verify, \
         patch("app.get_or_create_user_google", new_callable=AsyncMock) as mock_get_create, \
         patch("app.create_jwt_token", return_value="mock.jwt.token"):

        mock_verify.return_value = mock_user_data
        
        # Configure the mock to return a user-like object that satisfies UserInfo model
        mock_user_obj = MagicMock()
        mock_user_obj.id = 123
        mock_user_obj.email = "test@example.com"
        mock_user_obj.name = "Test User"
        mock_user_obj.picture = "http://pic.com"
        mock_user_obj.role = "creator"
        mock_user_obj.email_verified = True
        mock_user_obj.auth_providers = ["google"]
        mock_user_obj.created_at = datetime.now()
        mock_user_obj.last_login = datetime.now()
        
        mock_get_create.return_value = mock_user_obj
        
        # Payload uses id_token
        response = await client.post("/auth/google", json={"id_token": mock_token})
        
        # We expect 200 OK and a token
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"
        assert data["user"]["email"] == "test@example.com"

@pytest.mark.asyncio
async def test_email_login_request_valid(client: AsyncClient):
    """Test requesting a magic link with valid corporate email"""
    
    with patch("app.create_verification_token", return_value="magic-token-123"), \
         patch("utils.email_validator.validate_email_format", return_value=True), \
         patch("utils.email_validator.is_corporate_email", return_value=True), \
         patch("utils.email_service.send_magic_link_email") as mock_send:
         
         response = await client.post("/auth/email/request-magic-link", json={"email": "corp@company.com"})
         
         assert response.status_code == 200
         assert "Check your email" in response.json()["message"]
         mock_send.assert_called_once()

@pytest.mark.asyncio
async def test_email_login_request_invalid_format(client: AsyncClient):
    """Test requesting a magic link with invalid email format"""
    
    with patch("utils.email_validator.validate_email_format", return_value=False):
         response = await client.post("/auth/email/request-magic-link", json={"email": "looks@valid.com"})
         assert response.status_code == 400
         assert "valid email" in response.json()["detail"].lower()
