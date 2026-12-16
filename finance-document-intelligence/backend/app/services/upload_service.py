"""Uploading a new document to the configured S3 prefix.

What this does, in order (nothing is written until every check has passed):

1. Check the file name, then the content: a complete PDF, within the size limit, without scripts or embedded files.
2. List the PDFs already in the prefix. The folder must be one of the existing folders, the name must be free and
   the content must not equal an existing document (compared by MD5 against the S3 ETag).
3. Upload with ``If-None-Match: *`` and a SHA-256 that S3 verifies, so nothing is overwritten or corrupted.
4. Read the object back (HeadObject) and compare its size and SHA-256. Only then is the document ``UPLOADED``.

Starting the Knowledge Base ingestion and watching the graph are separate steps (later milestones).
"""

from __future__ import annotations

import base64
import hashlib
import logging

from app.aws.s3_service import S3Service
from app.config import Settings
from app.schemas.document import DocumentMetadata
from app.schemas.upload import ProcessingStatus, UploadOptions, UploadResponse
from app.services import categories as catalogue
from app.services.document_service import UNCATEGORIZED, DocumentService
from app.utils.exceptions import AwsServiceUnavailable, Conflict
from app.utils.validators import sanitize_upload_filename, validate_pdf_content, validate_upload_category

logger = logging.getLogger("finance_intelligence.upload")

ACCEPTED_EXTENSIONS = [".pdf"]
ACCEPTED_CONTENT_TYPES = ["application/pdf"]


class UploadService:
    def __init__(self, s3: S3Service, documents: DocumentService, settings: Settings) -> None:
        self._s3 = s3
        self._documents = documents
        self._settings = settings

    # ------------------------------------------------------------------ #
    def _existing(self):
        items, truncated = self._s3.list_pdfs()
        if truncated:
            # With a partial listing a duplicate could be missed, so refuse instead of guessing.
            raise Conflict("There are too many documents to check for duplicates. Nothing was uploaded.")
        folders = {self._documents.category_of(item.key) for item in items} - {UNCATEGORIZED}  # folders that hold a PDF now
        return items, folders

    def options(self) -> UploadOptions:
        _, folders = self._existing()
        choices = catalogue.options(folders)
        return UploadOptions(
            categories=[choice.id for choice in choices],
            category_options=choices,
            accepted_extensions=list(ACCEPTED_EXTENSIONS),
            accepted_content_types=list(ACCEPTED_CONTENT_TYPES),
            max_bytes=self._settings.upload_max_bytes,
        )

    # ------------------------------------------------------------------ #
    def upload(self, *, category: str, filename: str, data: bytes) -> UploadResponse:
        name = sanitize_upload_filename(filename)
        validate_pdf_content(data, self._settings.upload_max_bytes)

        items, folders = self._existing()
        category = validate_upload_category(category, catalogue.allowed_ids(folders))
        key = f"{self._settings.s3_prefix}{category}/{name}"

        if any(item.key == key for item in items):
            raise Conflict(
                "A document with this name already exists in this folder. It was not changed.",
                details={"reason": "name_exists"},
            )
        md5 = hashlib.md5(data, usedforsecurity=False).hexdigest()  # S3 ETag of a plain upload; a fingerprint, not security
        twin = next((item for item in items if item.etag == md5), None)
        if twin is not None:
            raise Conflict(
                f"This file is already stored as '{twin.key.rsplit('/', 1)[-1]}'. It was not uploaded again.",
                details={"reason": "same_content", "existing_document_id": self._documents.to_metadata(twin).document_id},
            )

        digest = hashlib.sha256(data)
        sha256_hex = digest.hexdigest()
        sha256_b64 = base64.b64encode(digest.digest()).decode("ascii")
        self._s3.put_new_document(
            key, data, sha256_b64=sha256_b64, metadata={"sha256": sha256_hex, "uploaded-by": "finance-document-intelligence"}
        )

        stored = self._s3.head_with_checksum(key)  # AWS confirms what it holds before success is reported
        if stored.size != len(data) or (stored.sha256_b64 is not None and stored.sha256_b64 != sha256_b64):
            logger.error("S3 holds a different object than was uploaded: %s", key)
            raise AwsServiceUnavailable(
                "S3 stored the file, but its size or checksum does not match what was sent. Do not use this upload.",
                details={"operation": "PutObject", "reason": "verification_failed"},
            )
        logger.info("uploaded %s (%d bytes)", key, len(data))
        metadata: DocumentMetadata = self._documents.to_metadata(stored)
        return UploadResponse(
            document=metadata,
            status=ProcessingStatus.UPLOADED,
            sha256=sha256_hex,
            message="The document is stored in S3. It is not searchable or in the graph until it has been ingested.",
        )
