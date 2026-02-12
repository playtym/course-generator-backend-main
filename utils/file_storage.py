"""
File Storage Service for handling uploads.

Uses Cloudinary for cloud storage with automatic fallback to local filesystem.
"""

import io
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

import cloudinary
import cloudinary.api
import cloudinary.uploader
from fastapi import UploadFile

from models.content_models import SubBlockAttachment


class FileStorageService:
    """
    Handle file uploads to Cloudinary (cloud storage).

    Automatically extracts metadata and returns public URLs.
    """

    def __init__(self):
        """
        Initialize storage service with Cloudinary configuration from environment variables.
        """
        # Configure Cloudinary from environment variables
        cloudinary.config(
            cloud_name=os.getenv("CLOUDINARY_CLOUD_NAME"),
            api_key=os.getenv("CLOUDINARY_API_KEY"),
            api_secret=os.getenv("CLOUDINARY_API_SECRET"),
            secure=True
        )

        # Check if Cloudinary is configured
        self.cloudinary_enabled = all([
            os.getenv("CLOUDINARY_CLOUD_NAME"),
            os.getenv("CLOUDINARY_API_KEY"),
            os.getenv("CLOUDINARY_API_SECRET")
        ])

        if not self.cloudinary_enabled:
            print("[WARNING] Cloudinary not configured. Set CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, and CLOUDINARY_API_SECRET environment variables.")

    async def upload_file(
        self,
        file: UploadFile,
        course_id: str,
        block_number: int,
        sub_block_index: int,
        file_type: str,
        user_id: int
    ) -> SubBlockAttachment:
        """
        Upload file to Cloudinary and return metadata.

        Args:
            file: FastAPI UploadFile object
            course_id: Course identifier
            block_number: Block number (1-based)
            sub_block_index: Sub-block index (0-based)
            file_type: One of 'image', 'video', 'audio'
            user_id: ID of user uploading the file

        Returns:
            SubBlockAttachment with all metadata including Cloudinary URL

        Raises:
            Exception if file cannot be uploaded or Cloudinary not configured
        """
        if not self.cloudinary_enabled:
            raise Exception("Cloudinary is not configured. Please set environment variables.")

        # Generate unique public_id for Cloudinary
        file_ext = Path(file.filename).suffix.lower()
        unique_filename = f"{uuid.uuid4()}{file_ext}"

        # Organize files by course/block/sub-block in Cloudinary folders
        folder = f"courses/{course_id}/block_{block_number}/sub_{sub_block_index}"
        public_id = f"{folder}/{Path(unique_filename).stem}"  # Remove extension, Cloudinary adds it

        try:
            # Determine resource type for Cloudinary
            resource_type = "auto"  # Cloudinary auto-detects
            if file_type == "video":
                resource_type = "video"
            elif file_type == "audio":
                resource_type = "raw"  # Audio files use 'raw' type
            elif file_type == "image":
                resource_type = "image"

            # Upload to Cloudinary
            upload_result = cloudinary.uploader.upload(
                file.file,
                public_id=public_id,
                resource_type=resource_type,
                folder=folder,
                overwrite=False,
                unique_filename=True
            )

            # Extract metadata from Cloudinary response
            storage_url = upload_result["secure_url"]
            file_size = upload_result.get("bytes", 0)
            width = upload_result.get("width")
            height = upload_result.get("height")
            cloudinary_public_id = upload_result["public_id"]

        except Exception as e:
            raise Exception(f"Failed to upload to Cloudinary: {str(e)}")

        # Generate timestamp
        uploaded_at = datetime.utcnow().isoformat() + "Z"

        # Generate attachment ID
        attachment_id = str(uuid.uuid4())

        return SubBlockAttachment(
            id=attachment_id,
            filename=unique_filename,
            original_filename=file.filename,
            file_type=file_type,
            storage_path=cloudinary_public_id,  # Store Cloudinary public_id for deletion
            storage_url=storage_url,  # Full Cloudinary URL
            mime_type=file.content_type,
            size_bytes=file_size,
            uploaded_at=uploaded_at,
            width=width,
            height=height
        )

    async def upload_document(
        self,
        file: UploadFile,
        course_id: str,
        ingestion_session_id: str,
        user_id: int
    ) -> dict:
        """
        Upload a document (PDF) to Cloudinary and return metadata.

        Args:
            file: FastAPI UploadFile object
            course_id: Course identifier
            ingestion_session_id: Ingestion session identifier
            user_id: ID of user uploading the file

        Returns:
            Dict with storage metadata

        Raises:
            Exception if file cannot be uploaded or Cloudinary not configured
        """
        if not self.cloudinary_enabled:
            raise Exception("Cloudinary is not configured. Please set environment variables.")

        file_ext = Path(file.filename).suffix.lower()
        unique_filename = f"{uuid.uuid4()}{file_ext}"

        folder = f"courses/{course_id}/ingestion/{ingestion_session_id}"
        public_id = f"{folder}/{Path(unique_filename).stem}"

        try:
            upload_result = cloudinary.uploader.upload(
                file.file,
                public_id=public_id,
                resource_type="raw",
                folder=folder,
                overwrite=False,
                unique_filename=True
            )

            storage_url = upload_result["secure_url"]
            file_size = upload_result.get("bytes", 0)
            cloudinary_public_id = upload_result["public_id"]

        except Exception as e:
            raise Exception(f"Failed to upload document to Cloudinary: {str(e)}")

        return {
            "filename": unique_filename,
            "original_filename": file.filename,
            "storage_path": cloudinary_public_id,
            "storage_url": storage_url,
            "mime_type": file.content_type,
            "size_bytes": file_size
        }

    async def upload_ingestion_artifact(
        self,
        data: bytes,
        file_ext: str,
        mime_type: str,
        course_id: str,
        ingestion_session_id: str,
        artifact_id: str,
        artifact_type: str
    ) -> dict:
        """
        Upload ingestion artifacts (images/tables) to Cloudinary and return metadata.

        Args:
            data: Raw bytes for the artifact
            file_ext: File extension (e.g., ".png", ".csv")
            mime_type: MIME type for the artifact
            course_id: Course identifier
            ingestion_session_id: Ingestion session identifier
            artifact_id: Unique artifact identifier (used for naming)
            artifact_type: "image" or "table"
        """
        if not self.cloudinary_enabled:
            raise Exception("Cloudinary is not configured. Please set environment variables.")

        normalized_ext = file_ext if file_ext.startswith(".") else f".{file_ext}"
        unique_filename = f"{artifact_id}{normalized_ext}"

        folder = f"courses/{course_id}/ingestion/{ingestion_session_id}/artifacts"
        public_id = f"{folder}/{artifact_id}"

        resource_type = "image" if artifact_type == "image" else "raw"

        try:
            upload_result = cloudinary.uploader.upload(
                io.BytesIO(data),
                public_id=public_id,
                resource_type=resource_type,
                folder=folder,
                overwrite=False,
                unique_filename=False
            )

            storage_url = upload_result["secure_url"]
            file_size = upload_result.get("bytes", len(data))
            cloudinary_public_id = upload_result["public_id"]
            width = upload_result.get("width")
            height = upload_result.get("height")

        except Exception as e:
            raise Exception(f"Failed to upload ingestion artifact: {str(e)}")

        return {
            "filename": unique_filename,
            "storage_path": cloudinary_public_id,
            "storage_url": storage_url,
            "mime_type": mime_type,
            "size_bytes": file_size,
            "width": width,
            "height": height
        }

    async def delete_file(self, storage_path: str) -> bool:
        """
        Delete file from Cloudinary.

        Args:
            storage_path: Cloudinary public_id (stored in database)

        Returns:
            True if deleted successfully, False otherwise
        """
        if not self.cloudinary_enabled:
            print("[WARNING] Cloudinary not configured. Cannot delete file.")
            return False

        try:
            # Determine resource type from public_id
            # If it contains 'video', it's a video, otherwise try image first
            if "video" in storage_path.lower():
                resource_type = "video"
            else:
                resource_type = "image"

            # Try to delete
            result = cloudinary.uploader.destroy(storage_path, resource_type=resource_type)

            # If not found as image, try as raw (for audio)
            if result.get("result") == "not found" and resource_type == "image":
                result = cloudinary.uploader.destroy(storage_path, resource_type="raw")

            if result.get("result") == "ok":
                return True
            else:
                print(f"[WARNING] Cloudinary deletion result: {result.get('result')}")
                return False

        except Exception as e:
            print(f"[ERROR] Failed to delete file from Cloudinary: {e}")
            return False

    def get_file_url(self, storage_path: str) -> str:
        """
        Get publicly accessible URL for file from Cloudinary.

        Args:
            storage_path: Cloudinary public_id

        Returns:
            Full Cloudinary URL (already stored in storage_url, this is for compatibility)
        """
        # This is not needed for Cloudinary since we store the full URL
        # But keeping for API compatibility
        return storage_path

    def file_exists(self, storage_path: str) -> bool:
        """
        Check if file exists in Cloudinary.

        Args:
            storage_path: Cloudinary public_id

        Returns:
            True if file exists, False otherwise
        """
        if not self.cloudinary_enabled:
            return False

        try:
            # Try to get resource info
            cloudinary.api.resource(storage_path)
            return True
        except Exception:
            return False
