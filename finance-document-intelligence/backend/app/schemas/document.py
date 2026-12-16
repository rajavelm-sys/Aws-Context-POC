"""Document-related models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class SourceReference(BaseModel):
    """Pointer back to the document (and passage) a piece of information came from.

    Every field except the document identity is optional because AWS does not
    return all of them for every retrieval result.
    """

    document_id: str | None = Field(
        default=None, description="Opaque id usable with /api/documents/{document_id}."
    )
    document_name: str | None = None
    s3_key: str | None = None
    s3_uri: str | None = None
    page_number: int | None = None
    excerpt: str | None = Field(default=None, description="Retrieved passage text, if returned by AWS.")
    score: float | None = Field(default=None, description="Retrieval relevance score, if returned by AWS.")


class DocumentMetadata(BaseModel):
    """Metadata of one PDF stored under the configured S3 prefix."""

    document_id: str = Field(description="Opaque, URL-safe id (base64url of the S3 key).")
    name: str
    s3_key: str
    category: str = Field(description="The S3 folder under the configured prefix, or 'uncategorized'.")
    category_label: str | None = Field(default=None, description="The name shown for the category, for example 'Supplier Contract'.")
    file_type: str = "pdf"
    size_bytes: int
    last_modified: datetime | None = None


class DocumentList(BaseModel):
    documents: list[DocumentMetadata]
    total: int
    prefix: str
    truncated: bool = Field(
        default=False, description="True when the bucket held more objects than the listing limit."
    )


class PreviewUrl(BaseModel):
    """Short-lived presigned URL (SigV4) for an inline PDF preview. Treat it like a password."""

    document_id: str
    url: str
    expires_in_seconds: int
    expires_at: datetime
