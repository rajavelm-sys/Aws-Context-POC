"""Document business logic: S3 objects -> ``DocumentMetadata`` and PDF preview URLs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.aws.s3_service import S3Object, S3Service
from app.config import Settings
from app.schemas.document import DocumentList, DocumentMetadata, PreviewUrl
from app.services.categories import label_for
from app.utils.validators import decode_document_id, encode_document_id

UNCATEGORIZED = "uncategorized"


class DocumentService:
    def __init__(self, s3: S3Service, settings: Settings) -> None:
        self._s3 = s3
        self._settings = settings

    # ------------------------------------------------------------------ #
    def category_of(self, key: str) -> str:
        """The first folder under the configured prefix, or 'uncategorized' for a PDF at the prefix root."""
        relative = key[len(self._settings.s3_prefix):]
        return relative.split("/", 1)[0] if "/" in relative else UNCATEGORIZED

    def to_metadata(self, item: S3Object) -> DocumentMetadata:
        return DocumentMetadata(
            document_id=encode_document_id(item.key),
            name=item.key.rsplit("/", 1)[-1],
            s3_key=item.key,
            category=self.category_of(item.key),
            category_label=label_for(self.category_of(item.key)),
            file_type="pdf",
            size_bytes=item.size,
            last_modified=item.last_modified,
        )

    # ------------------------------------------------------------------ #
    def list_documents(self) -> DocumentList:
        items, truncated = self._s3.list_pdfs()
        documents = sorted((self.to_metadata(i) for i in items), key=lambda d: (d.category, d.name.lower()))
        return DocumentList(
            documents=documents, total=len(documents), prefix=self._settings.s3_prefix, truncated=truncated
        )

    def get_document(self, document_id: str) -> DocumentMetadata:
        key = decode_document_id(document_id, self._settings.s3_prefix)
        return self.to_metadata(self._s3.head(key))

    def preview(self, document_id: str) -> PreviewUrl:
        """A short-lived presigned URL. The object is checked first, so a missing document is a clean 404."""
        key = decode_document_id(document_id, self._settings.s3_prefix)
        self._s3.head(key)
        seconds = self._settings.preview_url_expiry_seconds
        url = self._s3.presign_get(key, seconds)
        return PreviewUrl(
            document_id=encode_document_id(key),
            url=url,
            expires_in_seconds=seconds,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=seconds),
        )
