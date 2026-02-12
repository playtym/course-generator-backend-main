"""Ingestion service helpers (sessions, documents, processing)."""

from typing import Optional

from fastapi import UploadFile

from database import pg_storage
from ingestion_experiments.processor import (
    process_ingestion_session as process_ingestion_session_internal,
)
from utils.file_storage import FileStorageService

_file_storage = FileStorageService()


async def start_ingestion_session(course_id: str, user_id: int) -> dict:
    """Create a new ingestion session for a course."""
    return await pg_storage.create_ingestion_session(course_id, user_id)


async def upload_ingestion_document(
    file: UploadFile,
    course_id: str,
    ingestion_session_id: str,
    user_id: int
) -> dict:
    """Upload a PDF to storage and create a document record."""
    upload_result = await _file_storage.upload_document(
        file=file,
        course_id=course_id,
        ingestion_session_id=ingestion_session_id,
        user_id=user_id
    )
    return await pg_storage.create_ingestion_document(ingestion_session_id, upload_result)


async def get_ingestion_session(session_id: str, user_id: int) -> Optional[dict]:
    """Fetch ingestion session with ownership guard."""
    return await pg_storage.get_ingestion_session(session_id, user_id)


async def list_ingestion_documents(session_id: str, user_id: int) -> list:
    """List documents for an ingestion session."""
    return await pg_storage.list_ingestion_documents(session_id, user_id)


async def process_ingestion_session(
    course_id: str,
    ingestion_session_id: str,
    user_id: int
) -> dict:
    """Run ingestion processing (download → extract → summarize → save)."""
    return await process_ingestion_session_internal(
        course_id=course_id,
        ingestion_session_id=ingestion_session_id,
        user_id=user_id
    )
