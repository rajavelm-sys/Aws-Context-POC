"""Application exceptions and translation of AWS errors into HTTP errors.

Design notes
------------
* Services raise ``AppError`` subclasses (or let boto3 errors propagate).
* ``translate_aws_error`` converts boto3/botocore exceptions into ``AppError``
  values with a safe, human-readable message. For permission problems it names
  the denied operation (and the IAM action, when AWS reports it) so the user
  knows exactly which permission is missing.
* Messages never include credentials, tokens or request signatures.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    EndpointConnectionError,
    NoCredentialsError,
    NoRegionError,
    PartialCredentialsError,
    ProfileNotFound,
    TokenRetrievalError,
    UnauthorizedSSOTokenError,
)


logger = logging.getLogger("finance_intelligence.aws")


class AppError(Exception):
    """Base class for errors that map cleanly onto an HTTP response."""

    status_code: int = 500
    code: str = "internal_error"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class ConfigurationError(Exception):
    """Raised at startup when required configuration is missing or invalid."""


class ValidationFailed(AppError):
    status_code = 400
    code = "validation_error"


class NotFound(AppError):
    status_code = 404
    code = "not_found"


class Conflict(AppError):
    """The request is valid but the data is ambiguous (for example a duplicated invoice number)."""

    status_code = 409
    code = "conflict"


class PayloadTooLarge(AppError):
    """The uploaded file is larger than the configured limit."""

    status_code = 413
    code = "payload_too_large"


class UnsupportedMediaType(AppError):
    """The uploaded file is not a type the application accepts."""

    status_code = 415
    code = "unsupported_media_type"


class DeletionDisabled(AppError):
    """Document deletion is switched off (`DOCUMENT_DELETION_ENABLED` is not true). Nothing was changed."""

    status_code = 403
    code = "deletion_disabled"


class GraphDeletionDisabled(AppError):
    """Removing entities from the AWS Context graph is switched off, or not safe to run. Nothing was changed."""

    status_code = 403
    code = "graph_deletion_disabled"


class AccessDenied(AppError):
    """The AWS identity lacks a permission. ``details`` names the operation."""

    status_code = 403
    code = "aws_access_denied"


class AwsCredentialsError(AppError):
    status_code = 503
    code = "aws_credentials_unavailable"


class AwsServiceUnavailable(AppError):
    status_code = 502
    code = "aws_service_error"


class AwsThrottled(AppError):
    status_code = 429
    code = "aws_throttled"


class RateLimited(AppError):
    """This application's own request limit (not AWS throttling, which is ``AwsThrottled``)."""

    status_code = 429
    code = "rate_limited"


class UploadBusy(AppError):
    """Too many uploads are being received at the same time."""

    status_code = 429
    code = "upload_busy"


class UpstreamTimeout(AppError):
    status_code = 504
    code = "aws_timeout"


@dataclass(frozen=True)
class ErrorInfo:
    """Structured description of a failed AWS call, safe to return to clients."""

    code: str
    message: str
    operation: str | None = None
    aws_error_code: str | None = None
    missing_permission: str | None = None


# Error codes are compared case-insensitively. Errors raised inside an event stream (for example
# the assistant's AgenticRetrieveStream) arrive with a lower-case first letter ("accessDeniedException"),
# while ordinary API errors use "AccessDeniedException".
#
# The identity is valid but not allowed to do this.
_ACCESS_DENIED_CODES = {
    "accessdenied",
    "accessdeniedexception",
    "unauthorizedoperation",
    "authorizationerror",
    "403",
}
# The identity itself is not accepted (bad / expired / malformed credentials).
_CREDENTIAL_CODES = {
    "expiredtoken",
    "expiredtokenexception",
    "requestexpired",
    "unrecognizedclientexception",
    "invalidclienttokenid",
    "invalidaccesskeyid",
    "invalidtoken",
    "signaturedoesnotmatch",
    "invalidsignatureexception",
}
_THROTTLE_CODES = {
    "throttling",
    "throttlingexception",
    "throttledexception",
    "toomanyrequestsexception",
    "requestlimitexceeded",
    "slowdown",
    "servicequotaexceededexception",
}
_NOT_FOUND_CODES = {
    "nosuchkey",
    "nosuchbucket",
    "404",
    "notfound",
    "resourcenotfoundexception",
}

# Matches "... is not authorized to perform: bedrock:Retrieve on resource: ..."
_PERMISSION_RE = re.compile(r"not authorized to perform:\s*([A-Za-z0-9\-]+:[A-Za-z0-9*]+)")


def _extract_permission(message: str) -> str | None:
    match = _PERMISSION_RE.search(message or "")
    return match.group(1) if match else None


# The IAM action(s) behind each AWS operation this application may call, from the official AWS service
# authorization reference (checked in Milestone 2). Used when AWS does not name the missing action itself:
# S3 usually answers a denied request with only "Access Denied" (HeadObject has no message body at all).
# A test pins this map to the read-only allowlist, so the two cannot drift apart.
OPERATION_IAM_ACTIONS: dict[str, str] = {
    "ListObjectsV2": "s3:ListBucket",
    "PutObject": "s3:PutObject",
    "DeleteObject": "s3:DeleteObject",
    "StartIngestionJob": "bedrock:StartIngestionJob and bedrock:AssociateThirdPartyKnowledgeBase",
    "GetIngestionJob": "bedrock:GetIngestionJob",
    "ListKnowledgeBaseDocuments": "bedrock:ListKnowledgeBaseDocuments",
    "HeadObject": "s3:GetObject",
    "GetObject": "s3:GetObject",
    "GetCallerIdentity": "(none: always allowed)",
    "GetKnowledgeBase": "bedrock:GetKnowledgeBase",
    "GetDataSource": "bedrock:GetDataSource",
    "ListIngestionJobs": "bedrock:ListIngestionJobs",
    "Retrieve": "bedrock:Retrieve",
    "AgenticRetrieveStream": "bedrock:AgenticRetrieveStream and bedrock:Retrieve",
    "GetDocumentContent": "bedrock:GetDocumentContent",
    "GetAgentContext": "context:GetAgentContext",
    "ListConnections": "context:ListConnections",
    "ListOntologies": "context:ListOntologies",
    "GetOntology": "context:GetOntology",
    "SearchAgentContext": "context:SearchAgentContext",
    "TraverseAgentContext": "context:TraverseAgentContext",
    "ListChangeSets": "context:ListChangeSets",
    "ListChangeSetOperations": "context:ListChangeSetOperations",
    "GetChangeSet": "context:GetChangeSet",
    "ListCurationPolicies": "context:ListCurationPolicies",
    "GetCurationPolicy": "context:GetCurationPolicy",
    "ListCurationProposals": "context:ListCurationProposals",
    "GetCurationProposal": "context:GetCurationProposal",
    "CreateChangeSet": "context:CreateChangeSet",
    "AcceptCurationProposal": "context:AcceptCurationProposal",
    "RejectCurationProposal": "context:RejectCurationProposal",
}


def describe_client_error(error: ClientError, operation: str | None = None) -> ErrorInfo:
    """Convert a botocore ``ClientError`` into an ``ErrorInfo``."""
    err = error.response.get("Error", {}) if hasattr(error, "response") else {}
    aws_code = str(err.get("Code", "Unknown"))
    aws_message = str(err.get("Message", "") or "")
    # The operation name carried by the error itself is authoritative. A caller-supplied
    # label is only a fallback, so a descriptive label can never replace the real operation.
    operation = getattr(error, "operation_name", None) or operation

    code_key = aws_code.casefold()

    if code_key in _CREDENTIAL_CODES:
        return ErrorInfo(
            code=AwsCredentialsError.code,
            message=(
                "AWS credentials are invalid or have expired. "
                "Run 'aws login' (or 'aws sso login') and retry."
            ),
            operation=operation,
            aws_error_code=aws_code,
        )
    if code_key in _ACCESS_DENIED_CODES:
        reported = _extract_permission(aws_message)  # the action AWS itself named, if it did
        permission = reported or OPERATION_IAM_ACTIONS.get(operation or "")
        qualifier = "Missing permission" if reported else "Permission normally required"
        needed = f" {qualifier}: {permission}." if permission else ""
        return ErrorInfo(
            code=AccessDenied.code,
            message=f"Access denied for AWS operation '{operation}'.{needed}",
            operation=operation,
            aws_error_code=aws_code,
            missing_permission=permission,
        )
    if code_key in _THROTTLE_CODES:
        return ErrorInfo(
            code=AwsThrottled.code,
            message=f"AWS throttled the request for '{operation}'. Retry in a moment.",
            operation=operation,
            aws_error_code=aws_code,
        )
    if code_key in _NOT_FOUND_CODES:
        return ErrorInfo(
            code=NotFound.code,
            message=f"AWS resource not found for '{operation}'.",
            operation=operation,
            aws_error_code=aws_code,
        )
    # Any other AWS error. The client gets the error CODE only; AWS's own wording (which can contain resource names,
    # account ids or request details) stays in the server log.
    _log_aws_error(error, aws_code, aws_message, operation)
    return ErrorInfo(
        code=AwsServiceUnavailable.code,
        message=f"AWS returned an error for '{operation}': {aws_code}. See the backend log for details.",
        operation=operation,
        aws_error_code=aws_code,
    )


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def _log_aws_error(error: Any, aws_code: str, aws_message: str, operation: str | None) -> None:
    """Log what AWS said, once, on the server: code, operation, HTTP status, request id and a shortened message."""
    metadata = error.response.get("ResponseMetadata", {}) if hasattr(error, "response") else {}
    logger.warning(
        "AWS error on %s: code=%s http=%s request_id=%s message=%r",
        operation,
        aws_code,
        metadata.get("HTTPStatusCode"),
        metadata.get("RequestId"),
        _CONTROL_CHARS.sub(" ", aws_message)[:300],
    )


_CODE_TO_CLASS: dict[str, type[AppError]] = {
    AccessDenied.code: AccessDenied,
    AwsCredentialsError.code: AwsCredentialsError,
    AwsThrottled.code: AwsThrottled,
    NotFound.code: NotFound,
}


def translate_aws_error(error: BaseException, operation: str | None = None) -> AppError:
    """Map any boto3/botocore exception onto an ``AppError`` subclass."""
    if isinstance(error, AppError):
        return error

    if isinstance(
        error,
        (
            NoCredentialsError,
            PartialCredentialsError,
            ProfileNotFound,
            TokenRetrievalError,
            UnauthorizedSSOTokenError,
        ),
    ):
        return AwsCredentialsError(
            "No usable AWS credentials were found. Configure the AWS CLI "
            "(aws login / aws sso login / aws configure) and restart the backend.",
            details={"operation": operation},
        )
    if isinstance(error, NoRegionError):
        return AwsCredentialsError("No AWS region configured. Set AWS_REGION in backend/.env.")
    if isinstance(error, EndpointConnectionError):
        return AwsServiceUnavailable(
            "Could not reach the AWS endpoint. Check your network connection.",
            details={"operation": operation},
        )
    if isinstance(error, ClientError):
        info = describe_client_error(error, operation)
        details: dict[str, Any] = {
            "operation": info.operation,
            "aws_error_code": info.aws_error_code,
        }
        if info.missing_permission:
            details["missing_permission"] = info.missing_permission
        cls = _CODE_TO_CLASS.get(info.code, AwsServiceUnavailable)
        return cls(info.message, details=details)
    if isinstance(error, BotoCoreError):
        name = type(error).__name__
        if "Timeout" in name:
            return UpstreamTimeout(
                f"The AWS request for '{operation}' timed out.",
                details={"operation": operation},
            )
        return AwsServiceUnavailable(
            f"AWS SDK error during '{operation}': {name}.",
            details={"operation": operation},
        )
    return AppError(f"Unexpected error during '{operation}'.", details={"operation": operation})
