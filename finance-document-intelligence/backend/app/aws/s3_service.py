"""S3 access for the finance documents (reads, and the one approved write: uploading a new document).

* Lists PDF objects under the configured bucket and prefix.
* Reads object metadata for a validated key.
* Generates short-lived SigV4 presigned GET URLs for inline PDF preview.
* Uploads a NEW document with PutObject. The request carries ``If-None-Match: *``, so S3 refuses it when the
  key already exists: an existing document can never be overwritten.

Rules enforced here
-------------------
* The bucket always comes from configuration, never from a request.
* Every key is validated with ``validate_document_key`` before any S3 call, even though the
  API layer has already validated the document id (defense in depth).
* Only ListObjectsV2, HeadObject, a presigned GetObject and PutObject are used. The client itself refuses
  any other operation (see ``read_only_guard``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from app.aws.aws_clients import AwsClients
from app.config import Settings
from app.utils.exceptions import AccessDenied, Conflict, NotFound, translate_aws_error
from app.utils.validators import validate_document_key

# Safety limit for the listing. A bucket prefix larger than this is reported as truncated.
MAX_LISTED_OBJECTS = 5000
_NOT_FOUND_CODES = {"404", "NoSuchKey", "NotFound"}
# S3 answers a conditional write to an existing key with 412, or 409 when another write to it is in flight.
_ALREADY_EXISTS_CODES = {"PreconditionFailed", "ConditionalRequestConflict", "412"}


@dataclass(frozen=True)
class S3Object:
    key: str
    size: int
    last_modified: datetime | None
    etag: str | None = None  # without quotes. The MD5 of the content for a plain upload, but not for multipart or KMS objects
    sha256_b64: str | None = None  # only when asked for (HeadObject with ChecksumMode) and the object has one


class S3Service:
    def __init__(self, clients: AwsClients, settings: Settings) -> None:
        self._clients = clients
        self._settings = settings

    # ------------------------------------------------------------------ #
    def list_pdfs(self) -> tuple[list[S3Object], bool]:
        """Return every PDF under the prefix and whether the listing hit ``MAX_LISTED_OBJECTS``.

        Folder markers (keys ending in "/") and non-PDF objects are skipped.
        """
        s3 = self._clients.s3
        found: list[S3Object] = []
        try:
            paginator = s3.get_paginator("list_objects_v2")
            pages = paginator.paginate(
                Bucket=self._settings.s3_bucket_name,
                Prefix=self._settings.s3_prefix,
                PaginationConfig={"PageSize": 1000},
            )
            for page in pages:
                for entry in page.get("Contents", []):
                    key = entry["Key"]
                    if key.endswith("/") or not key.lower().endswith(".pdf"):
                        continue
                    if len(found) >= MAX_LISTED_OBJECTS:
                        return found, True
                    found.append(
                        S3Object(
                            key=key,
                            size=int(entry.get("Size", 0)),
                            last_modified=entry.get("LastModified"),
                            etag=str(entry["ETag"]).strip('"') if entry.get("ETag") else None,
                        )
                    )
        except (ClientError, BotoCoreError) as exc:
            raise translate_aws_error(exc, "ListObjectsV2") from exc
        return found, False

    def head(self, key: str) -> S3Object:
        """Metadata of one object. Raises ``NotFound`` when it does not exist."""
        key = validate_document_key(key, self._settings.s3_prefix)
        try:
            response: dict[str, Any] = self._clients.s3.head_object(Bucket=self._settings.s3_bucket_name, Key=key)
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) in _NOT_FOUND_CODES:
                raise NotFound("Document not found.") from exc
            raise translate_aws_error(exc, "HeadObject") from exc
        except BotoCoreError as exc:
            raise translate_aws_error(exc, "HeadObject") from exc
        return S3Object(key=key, size=int(response.get("ContentLength", 0)), last_modified=response.get("LastModified"))

    def exists(self, key: str) -> bool:
        """True when the object is there. Only a clean "not found" answer is False; any other error is raised.

        S3 answers HeadObject for a missing key with 403 (not 404) when the caller may not list the bucket. In that case the
        object is looked up with ListObjectsV2 on its exact key, which the documented minimal policy allows.
        """
        try:
            self.head(key)
        except NotFound:
            return False
        except AccessDenied:
            return self._listed(key)
        return True

    def _listed(self, key: str) -> bool:
        key = validate_document_key(key, self._settings.s3_prefix)
        try:
            response: dict[str, Any] = self._clients.s3.list_objects_v2(Bucket=self._settings.s3_bucket_name, Prefix=key, MaxKeys=1)
        except (ClientError, BotoCoreError) as exc:
            raise translate_aws_error(exc, "ListObjectsV2") from exc
        return any(entry.get("Key") == key for entry in response.get("Contents", []))
    def delete_object(self, key: str) -> None:
        """Delete ONE object: the configured bucket and a validated key inside the configured prefix.

        The key is validated here (prefix, no traversal, not a folder, a .pdf), and the guard on the client checks the
        bucket and prefix again before anything is sent. There is no version id, so on a bucket with versioning S3 would only
        add a delete marker; this bucket has no versioning. The result of S3 is not trusted: the caller confirms with ``exists``.
        """
        key = validate_document_key(key, self._settings.s3_prefix)
        try:
            self._clients.s3.delete_object(Bucket=self._settings.s3_bucket_name, Key=key)
        except (ClientError, BotoCoreError) as exc:
            raise translate_aws_error(exc, "DeleteObject") from exc
    def head_with_checksum(self, key: str) -> S3Object:
        """Like ``head``, and also returns the SHA-256 S3 stored for the object (None when it has none)."""
        key = validate_document_key(key, self._settings.s3_prefix)
        try:
            response: dict[str, Any] = self._clients.s3.head_object(
                Bucket=self._settings.s3_bucket_name, Key=key, ChecksumMode="ENABLED"
            )
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) in _NOT_FOUND_CODES:
                raise NotFound("Document not found.") from exc
            raise translate_aws_error(exc, "HeadObject") from exc
        except BotoCoreError as exc:
            raise translate_aws_error(exc, "HeadObject") from exc
        return S3Object(
            key=key,
            size=int(response.get("ContentLength", 0)),
            last_modified=response.get("LastModified"),
            etag=str(response["ETag"]).strip('"') if response.get("ETag") else None,
            sha256_b64=response.get("ChecksumSHA256"),
        )

    def put_new_document(self, key: str, body: bytes, *, sha256_b64: str, metadata: dict[str, str]) -> None:
        """Upload ``body`` as a NEW object. Raises ``Conflict`` when the key already exists (nothing is changed).

        S3 checks the SHA-256 against the bytes it received and rejects the upload on a mismatch.
        """
        key = validate_document_key(key, self._settings.s3_prefix)
        try:
            self._clients.s3.put_object(
                Bucket=self._settings.s3_bucket_name,
                Key=key,
                Body=body,
                ContentType="application/pdf",
                ChecksumSHA256=sha256_b64,
                IfNoneMatch="*",
                Metadata=metadata,
            )
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) in _ALREADY_EXISTS_CODES:
                raise Conflict(
                    "A document with this name already exists in this folder. It was not changed.",
                    details={"reason": "name_exists"},
                ) from exc
            raise translate_aws_error(exc, "PutObject") from exc
        except BotoCoreError as exc:
            raise translate_aws_error(exc, "PutObject") from exc

    def get_pdf_bytes(self, key: str, max_bytes: int) -> bytes | None:
        """The content of one stored PDF (GetObject, read-only), or ``None`` when it is larger than ``max_bytes``."""
        key = validate_document_key(key, self._settings.s3_prefix)
        try:
            response: dict[str, Any] = self._clients.s3.get_object(Bucket=self._settings.s3_bucket_name, Key=key)
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code")) in _NOT_FOUND_CODES:
                raise NotFound("Document not found.") from exc
            raise translate_aws_error(exc, "GetObject") from exc
        except BotoCoreError as exc:
            raise translate_aws_error(exc, "GetObject") from exc
        body = response["Body"]
        try:
            if int(response.get("ContentLength") or 0) > max_bytes:
                return None
            data = body.read(max_bytes + 1)
        except BotoCoreError as exc:
            raise translate_aws_error(exc, "GetObject") from exc
        finally:
            body.close()
        return None if len(data) > max_bytes else data

    def presign_get(self, key: str, expires_in: int | None = None) -> str:
        """A SigV4 presigned GET URL that shows the PDF inline. Signing is local (no AWS call)."""
        key = validate_document_key(key, self._settings.s3_prefix)
        seconds = expires_in or self._settings.preview_url_expiry_seconds
        try:
            return self._clients.s3.generate_presigned_url(
                "get_object",
                Params={
                    "Bucket": self._settings.s3_bucket_name,
                    "Key": key,
                    "ResponseContentType": "application/pdf",
                    "ResponseContentDisposition": "inline",
                },
                ExpiresIn=seconds,
            )
        except (ClientError, BotoCoreError) as exc:
            raise translate_aws_error(exc, "GetObject") from exc
