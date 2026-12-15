import pytest
from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
    NoCredentialsError,
    ParamValidationError,
    ReadTimeoutError,
)

from app.utils.exceptions import (
    AccessDenied,
    AppError,
    AwsCredentialsError,
    AwsServiceUnavailable,
    AwsThrottled,
    Conflict,
    NotFound,
    UpstreamTimeout,
    translate_aws_error,
)


def client_error(code: str, message: str = "", operation: str = "SomeOperation") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, operation)


def test_access_denied_names_the_operation_and_missing_permission():
    message = (
        "User: arn:aws:iam::123456789012:user/dev is not authorized to perform: "
        "bedrock:Retrieve on resource: arn:aws:bedrock:us-east-1:123456789012:knowledge-base/KB1"
    )
    result = translate_aws_error(client_error("AccessDeniedException", message, "Retrieve"))
    assert isinstance(result, AccessDenied)
    assert result.status_code == 403
    assert result.details["operation"] == "Retrieve"
    assert result.details["missing_permission"] == "bedrock:Retrieve"
    assert "bedrock:Retrieve" in result.message


def test_the_errors_own_operation_name_wins_over_a_caller_supplied_label():
    error = client_error("AccessDeniedException", "not authorized to perform: bedrock:Retrieve on x", "Retrieve")
    result = translate_aws_error(error, "Retrieve (1 query, 3 results)")
    assert result.details["operation"] == "Retrieve"
    assert "Retrieve (1 query" not in result.message


def test_caller_label_is_used_when_the_error_carries_no_operation_name():
    result = translate_aws_error(ReadTimeoutError(endpoint_url="https://example"), "Retrieve")
    assert result.details["operation"] == "Retrieve"


def test_s3_denials_that_name_no_action_still_name_the_iam_action_for_the_operation():
    """S3 answers with a bare 'Access Denied' (HeadObject with no body at all): the action comes from the operation."""
    listing = translate_aws_error(client_error("AccessDenied", "Access Denied", "ListObjectsV2"))
    assert isinstance(listing, AccessDenied)
    assert listing.details["missing_permission"] == "s3:ListBucket"
    assert "s3:ListBucket" in listing.message and "ListObjectsV2" in listing.message

    head = translate_aws_error(client_error("403", "", "HeadObject"))  # a HEAD response has no body, so no message
    assert head.details["missing_permission"] == "s3:GetObject"
    assert head.details["operation"] == "HeadObject"


def test_an_action_named_by_aws_wins_over_the_static_map_and_is_worded_differently():
    named = translate_aws_error(
        client_error("AccessDenied", "User is not authorized to perform: s3:ListBucketVersions on x", "ListObjectsV2")
    )
    assert named.details["missing_permission"] == "s3:ListBucketVersions"
    assert "Missing permission: s3:ListBucketVersions" in named.message
    inferred = translate_aws_error(client_error("AccessDenied", "Access Denied", "ListObjectsV2"))
    assert "Permission normally required: s3:ListBucket" in inferred.message  # not claimed as AWS's own statement


def test_an_operation_with_no_known_action_names_only_the_operation():
    result = translate_aws_error(client_error("AccessDenied", "Access Denied", "SomeFutureOperation"))
    assert isinstance(result, AccessDenied)
    assert result.details.get("missing_permission") is None  # nothing is guessed for an operation we do not know
    assert "SomeFutureOperation" in result.message and "permission" not in result.message.lower()


def test_the_iam_action_map_covers_exactly_the_read_only_allowlist():
    """If an operation is added to (or removed from) the allowlist, this map must change with it."""
    from app.aws.read_only_guard import READ_ONLY_OPERATIONS
    from app.utils.exceptions import OPERATION_IAM_ACTIONS

    from app.aws.read_only_guard import APPROVED_WRITE_OPERATIONS

    allowed = {operation for operations in (*READ_ONLY_OPERATIONS.values(), *APPROVED_WRITE_OPERATIONS.values()) for operation in operations}
    assert set(OPERATION_IAM_ACTIONS) == allowed


@pytest.mark.parametrize(
    "code", ["ExpiredToken", "ExpiredTokenException", "UnrecognizedClientException", "InvalidClientTokenId"]
)
def test_bad_or_expired_credentials_are_not_reported_as_missing_permissions(code):
    result = translate_aws_error(client_error(code, "The security token is invalid"))
    assert isinstance(result, AwsCredentialsError)
    assert result.status_code == 503
    assert "aws login" in result.message


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("accessDeniedException", AccessDenied),  # event-stream errors use a lower-case first letter
        ("AccessDeniedException", AccessDenied),
        ("ACCESSDENIED", AccessDenied),
        ("throttlingException", AwsThrottled),
        ("expiredTokenException", AwsCredentialsError),
        ("resourceNotFoundException", NotFound),
    ],
)
def test_error_codes_are_matched_case_insensitively(code, expected):
    assert isinstance(translate_aws_error(client_error(code, "not authorized to perform: bedrock:Retrieve on x")), expected)


def test_throttling_maps_to_429():
    result = translate_aws_error(client_error("ThrottlingException"))
    assert isinstance(result, AwsThrottled)
    assert result.status_code == 429


@pytest.mark.parametrize("code", ["NoSuchKey", "404", "ResourceNotFoundException"])
def test_missing_resources_map_to_404(code):
    result = translate_aws_error(client_error(code))
    assert isinstance(result, NotFound)
    assert result.status_code == 404


def test_unknown_aws_error_maps_to_502_and_keeps_the_code():
    result = translate_aws_error(client_error("ValidationException", "bad request", "Retrieve"))
    assert isinstance(result, AwsServiceUnavailable)
    assert result.status_code == 502
    assert result.details["aws_error_code"] == "ValidationException"


def test_missing_credentials_error_does_not_leak_anything():
    result = translate_aws_error(NoCredentialsError(), "ListObjectsV2")
    assert isinstance(result, AwsCredentialsError)
    assert "aws login" in result.message


def test_connection_failure_maps_to_502():
    result = translate_aws_error(EndpointConnectionError(endpoint_url="https://s3.us-east-1.amazonaws.com"))
    assert isinstance(result, AwsServiceUnavailable)


def test_timeouts_map_to_504():
    result = translate_aws_error(ReadTimeoutError(endpoint_url="https://example"), "Retrieve")
    assert isinstance(result, UpstreamTimeout)
    assert result.status_code == 504


def test_other_botocore_errors_map_to_502():
    result = translate_aws_error(ParamValidationError(report="bad parameter"), "Retrieve")
    assert isinstance(result, AwsServiceUnavailable)


def test_app_errors_pass_through_unchanged():
    original = NotFound("nope")
    assert translate_aws_error(original) is original


def test_unknown_exceptions_become_generic_app_errors_without_the_original_message():
    result = translate_aws_error(RuntimeError("secret internal detail"), "Retrieve")
    assert type(result) is AppError
    assert "secret internal detail" not in result.message


def test_conflict_is_a_409_for_ambiguous_data():
    error = Conflict("Invoice number 'X' appears in 2 documents.", details={"documents": ["a.pdf", "b.pdf"]})
    assert (error.status_code, error.code) == (409, "conflict")
    assert error.details["documents"] == ["a.pdf", "b.pdf"]
