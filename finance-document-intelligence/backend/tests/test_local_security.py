"""Security regression tests for the local-only demo (no AWS: every service is replaced or never reached).

What is pinned here (Milestone 16):
  * who may talk to the backend: loopback client address, local Host header, allowed Origin, no forwarding headers;
  * that the checks run in the right order next to CORS, so a valid preflight keeps working;
  * in-memory limits for the assistant, uploads and ingestion, and the cap on concurrent uploads;
  * safe error messages (AWS wording stays in the log), the masked account id, the security headers, the log content;
  * the AWS write allowlist, which must stay exactly PutObject and StartIngestionJob.
"""
from __future__ import annotations

import asyncio
import logging

import pytest
from botocore.exceptions import ClientError
from fastapi import APIRouter
from fastapi.testclient import TestClient

from app.aws.read_only_guard import APPROVED_WRITE_OPERATIONS, READ_ONLY_OPERATIONS, ReadOnlyViolation
from app.config import build_settings
from app.dependencies import provide_assistant_service, provide_ingestion_service, provide_upload_service
from app.logging_config import configure_logging
from app.main import create_app
from app.schemas.assistant import AskResponse
from app.schemas.health import AwsHealth, mask_account_id
from app.security import FORWARDING_HEADERS, host_name, is_loopback
from app.utils.exceptions import Conflict, RateLimited, UploadBusy, ValidationFailed, translate_aws_error
from app.utils.rate_limit import RateLimits, SlidingWindowLimiter
from tests.helpers import LOCAL_BASE_URL, LOCAL_CLIENT, make_clients, make_settings, local_test_client

ORIGIN = "http://localhost:5173"
TWIN_ORIGIN = "http://127.0.0.1:5173"
UPLOAD_URL = "/api/documents/upload?category=invoices&filename=a.pdf"
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeAssistant:
    def __init__(self) -> None:
        self.calls = 0

    def ask(self, question: str) -> AskResponse:
        self.calls += 1
        return AskResponse(question=question, answer=None, retrieval_status="no_relevant_information", message="none")


class FakeIngestion:
    def __init__(self) -> None:
        self.calls = 0

    def ingest(self, document_id: str):
        self.calls += 1
        raise ValidationFailed("fake: stops here, after the limit check")


class FakeUpload:
    def __init__(self) -> None:
        self.calls = 0

    def upload(self, **_: object):
        self.calls += 1
        raise Conflict("fake: stops here, after the limit and the slot")


def build(settings=None):
    """(client, app, fakes) with the three services that cost money or write replaced by counters."""
    app = create_app(settings or make_settings())
    fakes = {"assistant": FakeAssistant(), "ingest": FakeIngestion(), "upload": FakeUpload()}
    app.dependency_overrides[provide_assistant_service] = lambda: fakes["assistant"]
    app.dependency_overrides[provide_ingestion_service] = lambda: fakes["ingest"]
    app.dependency_overrides[provide_upload_service] = lambda: fakes["upload"]
    return local_test_client(app, raise_server_exceptions=False), app, fakes


def asgi(app, *, method="GET", path="/", headers=(), client=LOCAL_CLIENT):
    """Send one request straight into the application with EXACT headers and client address.

    A normal test client always adds a well formed Host header and a fixed client address; this lets a test send a
    missing or duplicate header, an IPv6 or non-loopback peer, or a forwarding header.
    """
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
        "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
        "headers": [(k.lower().encode(), v.encode("latin-1")) for k, v in headers],
        "client": client, "server": ("127.0.0.1", 8000),
    }
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    start = sent[0]
    body = b"".join(m.get("body", b"") for m in sent[1:])
    response_headers = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    return start["status"], response_headers, body.decode()


def code_of(body: str) -> str:
    import json

    return json.loads(body)["error"]["code"]


GOOD_HOST = ("host", "127.0.0.1:8000")


@pytest.fixture()
def app():
    return create_app(make_settings())


# =========================================================================== #
# 1. Client address (the real ASGI peer, never a header)
# =========================================================================== #
@pytest.mark.parametrize("address", ["127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1"])
def test_loopback_peers_are_accepted(app, address):
    status, _, _ = asgi(app, headers=[GOOD_HOST], client=(address, 5000))
    assert status == 200


@pytest.mark.parametrize(
    "client",
    [("192.168.1.10", 5000), ("10.0.0.5", 5000), ("8.8.8.8", 5000), ("::ffff:192.168.1.1", 5000), ("2001:db8::1", 5000),
     ("testclient", 5000), ("localhost", 5000), ("", 5000), ("not-an-ip", 5000), None],
)
def test_peers_that_are_not_loopback_are_refused(app, client):
    status, _, body = asgi(app, headers=[GOOD_HOST], client=client)
    assert status == 403 and code_of(body) == "client_not_allowed"


@pytest.mark.parametrize("address", ["127.0.0.1", "::1", "10.0.0.5", "localhost", "", "999.1.1.1"])
def test_is_loopback_only_for_real_loopback_addresses(address):
    assert is_loopback(address) is (address in ("127.0.0.1", "::1"))


def test_is_loopback_refuses_none():
    assert is_loopback(None) is False


@pytest.mark.parametrize("header", sorted(h.decode() for h in FORWARDING_HEADERS))
def test_a_forwarding_header_is_never_trusted_and_the_request_is_refused(app, header):
    """Even a header that claims the loopback address is refused: it could be the sign of a proxy that rewrote the peer."""
    status, _, body = asgi(app, headers=[GOOD_HOST, (header, "127.0.0.1")], client=LOCAL_CLIENT)
    assert status == 403 and code_of(body) == "client_not_allowed"


def test_a_forwarding_header_cannot_turn_a_remote_peer_into_a_local_one(app):
    status, _, body = asgi(app, headers=[GOOD_HOST, ("x-forwarded-for", "127.0.0.1")], client=("203.0.113.9", 5000))
    assert status == 403 and code_of(body) == "client_not_allowed"


# =========================================================================== #
# 2. Host header (DNS rebinding)
# =========================================================================== #
@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:8000", "LOCALHOST:5173", "[::1]:8000", "127.0.0.1", "localhost", " localhost:8000 "])
def test_local_host_names_are_accepted(app, host):
    status, _, _ = asgi(app, headers=[("host", host)])
    assert status == 200


@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:8000", "localhost.evil.example", "127.0.0.1.evil.test", "0.0.0.0:8000", "192.168.1.5:8000",
     "localhost:abc", "localhost:0", "localhost:99999", "localhost@evil.example", "localhost/evil", "[::1", "[::2]:8000",
     "::1", "localhost:80:90", "", "localhost.", "localhost evil", "xn--localhost"],
)
def test_other_host_names_are_refused(app, host):
    status, _, body = asgi(app, headers=[("host", host)])
    assert status == 403 and code_of(body) == "host_not_allowed"
    assert "evil" not in body  # the refused value is not reflected back


def test_a_missing_or_repeated_host_header_is_refused(app):
    assert asgi(app, headers=[])[0] == 403
    assert asgi(app, headers=[("host", "127.0.0.1:8000"), ("host", "127.0.0.1:8000")])[0] == 403
    assert asgi(app, headers=[("host", "127.0.0.1:8000"), ("host", "evil.example")])[0] == 403


@pytest.mark.parametrize("value,expected", [("LocalHost:8000", "localhost"), ("[::1]:80", "[::1]"), ("127.0.0.1", "127.0.0.1"), ("a b", None), ("", None), ("x:", None)])
def test_host_name_parsing(value, expected):
    assert host_name(value) == expected


def test_a_refused_request_never_reaches_a_route(app):
    called = []
    router = APIRouter()

    @router.get("/probe")
    def probe():
        called.append(1)
        return {}

    app.include_router(router)
    assert asgi(app, path="/probe", headers=[("host", "evil.example")])[0] == 403
    assert asgi(app, path="/probe", headers=[GOOD_HOST], client=("8.8.8.8", 1))[0] == 403
    assert asgi(app, path="/probe", headers=[GOOD_HOST, ("origin", "http://evil.example")])[0] == 403
    assert called == []
    assert asgi(app, path="/probe", headers=[GOOD_HOST])[0] == 200 and called == [1]


# =========================================================================== #
# 3. Origin header (cross-site requests that need no preflight)
# =========================================================================== #
@pytest.mark.parametrize("origin", [ORIGIN, TWIN_ORIGIN])
def test_the_frontend_origins_are_accepted(app, origin):
    status, headers, _ = asgi(app, headers=[GOOD_HOST, ("origin", origin)])
    assert status == 200 and headers["access-control-allow-origin"] == origin


@pytest.mark.parametrize(
    "origin",
    ["null", "http://evil.example", "http://localhost:5174", "https://localhost:5173", "http://localhost:5173.evil.test",
     "http://localhost:5173/", "HTTP://LOCALHOST:5173", "", "*", "http://127.0.0.1", "file://"],
)
def test_every_other_origin_is_refused_including_null(app, origin):
    status, headers, body = asgi(app, headers=[GOOD_HOST, ("origin", origin)])
    assert status == 403 and code_of(body) == "origin_not_allowed"
    assert "access-control-allow-origin" not in headers


def test_two_origin_headers_are_refused_even_when_one_is_allowed(app):
    status, _, body = asgi(app, headers=[GOOD_HOST, ("origin", ORIGIN), ("origin", "http://evil.example")])
    assert status == 403 and code_of(body) == "origin_not_allowed"


def test_a_request_without_origin_is_allowed_only_when_host_and_client_pass(app):
    assert asgi(app, headers=[GOOD_HOST])[0] == 200
    assert asgi(app, headers=[("host", "evil.example")])[0] == 403
    assert asgi(app, headers=[GOOD_HOST], client=("8.8.8.8", 1))[0] == 403


def test_a_cross_site_post_that_needs_no_preflight_is_refused_before_the_service_runs():
    client, _, fakes = build()
    for path in ("/api/documents/anything/ingest", "/api/assistant/ask"):
        response = client.post(path, headers={"Origin": "http://evil.example", "Content-Type": "text/plain"}, content=b"{}")
        assert response.status_code == 403 and response.json()["error"]["code"] == "origin_not_allowed"
    null = client.post("/api/documents/anything/ingest", headers={"Origin": "null"})
    assert null.status_code == 403 and null.json()["error"]["code"] == "origin_not_allowed"
    assert fakes["ingest"].calls == 0 and fakes["assistant"].calls == 0


def test_the_allowed_origin_reaches_the_service():
    client, _, fakes = build()
    response = client.post("/api/assistant/ask", headers={"Origin": ORIGIN}, json={"question": "What is outstanding?"})
    assert response.status_code == 200 and fakes["assistant"].calls == 1


def test_the_frontend_origin_must_be_local_at_startup():
    base = {"S3_BUCKET_NAME": "bucket-name", "BEDROCK_KNOWLEDGE_BASE_ID": "KB", "BEDROCK_DATA_SOURCE_ID": "DS",
            "AWS_CONTEXT_AGENT_CONTEXT_ID": "ac-1", "AWS_CONTEXT_CONNECTION_NAME": "c"}
    for good in ("http://localhost:5173", "http://127.0.0.1:5173", "http://[::1]:5173"):
        build_settings(env_file=None, environ={**base, "FRONTEND_ORIGIN": good})
    from app.utils.exceptions import ConfigurationError

    for bad in ("https://app.example.com", "http://10.0.0.5:5173", "http://localhost.evil.example", "http://user@localhost:5173", "http://localhost:5173/x"):
        with pytest.raises(ConfigurationError, match="FRONTEND_ORIGIN"):
            build_settings(env_file=None, environ={**base, "FRONTEND_ORIGIN": bad})


# =========================================================================== #
# 4. CORS stays strict, and the order of the layers keeps a valid preflight working
# =========================================================================== #
def test_the_middleware_order_is_cors_then_local_access_then_the_error_catcher(app):
    # The request-id layer (Batch C) is outermost so every request, also a refused one, gets an id and a log line; the
    # security layers keep their order inside it.
    assert [m.cls.__name__ for m in app.user_middleware] == ["RequestContextMiddleware", "CORSMiddleware", "LocalAccessMiddleware", "BaseHTTPMiddleware"]


@pytest.mark.parametrize("origin", [ORIGIN, TWIN_ORIGIN])
def test_a_valid_preflight_for_the_upload_still_works(app, origin):
    client = local_test_client(app)
    response = client.options(
        "/api/documents/upload",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "access-control-allow-credentials" not in response.headers


@pytest.mark.parametrize("origin", ["http://evil.example", "null", "http://localhost:3000"])
def test_a_foreign_preflight_is_refused_by_cors(app, origin):
    client = local_test_client(app)
    response = client.options(
        "/api/documents/upload",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"},
    )
    assert response.status_code == 400 and "access-control-allow-origin" not in response.headers


def test_destructive_methods_are_still_not_allowed_by_cors(app):
    response = local_test_client(app).options(
        "/api/documents", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "DELETE"}
    )
    assert response.status_code == 400


def test_a_refusal_for_an_allowed_origin_is_still_readable_by_the_browser(app):
    """CORS is the outer layer, so the frontend can read why it was refused (here: a bad Host)."""
    status, headers, body = asgi(app, headers=[("host", "evil.example"), ("origin", ORIGIN)])
    assert status == 403 and code_of(body) == "host_not_allowed"
    assert headers["access-control-allow-origin"] == ORIGIN


# =========================================================================== #
# 5. Security headers
# =========================================================================== #
def test_api_responses_carry_the_security_headers_and_are_not_cached(app):
    status, headers, _ = asgi(app, path="/api/nope", headers=[GOOD_HOST])
    assert status == 404
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["cache-control"] == "no-store"


def test_refusals_carry_the_security_headers_too(app):
    _, headers, _ = asgi(app, headers=[("host", "evil.example")])
    assert headers["x-content-type-options"] == "nosniff" and headers["x-frame-options"] == "DENY"


def test_the_root_page_is_not_given_a_cache_rule_but_has_the_other_headers(app):
    _, headers, _ = asgi(app, path="/", headers=[GOOD_HOST])
    assert "cache-control" not in headers and headers["x-content-type-options"] == "nosniff"


# =========================================================================== #
# 6. Rate limits
# =========================================================================== #
def test_the_window_allows_the_limit_blocks_the_next_and_frees_up_with_time():
    clock = Clock()
    limiter = SlidingWindowLimiter(3, window=60.0, clock=clock)
    assert [limiter.try_acquire() for _ in range(3)] == [0.0, 0.0, 0.0]
    clock.now += 10
    wait = limiter.try_acquire()
    assert wait == pytest.approx(50.0)  # the first hit leaves the window 50 s from now
    clock.now += 49.9
    assert limiter.try_acquire() > 0
    clock.now += 0.2
    assert limiter.try_acquire() == 0.0


def test_a_refused_attempt_does_not_extend_the_wait():
    clock = Clock()
    limiter = SlidingWindowLimiter(1, window=60.0, clock=clock)
    limiter.try_acquire()
    for _ in range(20):
        clock.now += 1
        assert limiter.try_acquire() > 0
    clock.now += 40.1  # 60.1 s after the only counted hit
    assert limiter.try_acquire() == 0.0


def test_the_limits_come_from_the_settings_and_are_independent():
    clock = Clock()
    limits = RateLimits(make_settings(assistant_rate_limit_per_minute=1, upload_rate_limit_per_minute=2, ingest_rate_limit_per_minute=3), clock=clock)
    limits.check("assistant")
    with pytest.raises(RateLimited) as caught:
        limits.check("assistant")
    assert caught.value.status_code == 429 and caught.value.code == "rate_limited"
    assert caught.value.details["limit_per_minute"] == 1 and caught.value.details["retry_after_seconds"] >= 1
    assert "1 per minute" in caught.value.message
    limits.check("upload"); limits.check("upload")
    with pytest.raises(RateLimited):
        limits.check("upload")
    for _ in range(3):
        limits.check("ingest")
    with pytest.raises(RateLimited):
        limits.check("ingest")


def test_the_assistant_endpoint_is_limited_and_a_blocked_question_never_reaches_bedrock():
    client, app, fakes = build(make_settings(assistant_rate_limit_per_minute=2))
    clock = Clock()
    app.state.limits = RateLimits(make_settings(assistant_rate_limit_per_minute=2), clock=clock)
    ask = lambda: client.post("/api/assistant/ask", json={"question": "What is outstanding?"})  # noqa: E731
    assert [ask().status_code, ask().status_code] == [200, 200]
    blocked = ask()
    assert blocked.status_code == 429 and blocked.json()["error"]["code"] == "rate_limited"
    assert blocked.headers["retry-after"] == str(blocked.json()["error"]["details"]["retry_after_seconds"])
    assert fakes["assistant"].calls == 2
    clock.now += 61
    assert ask().status_code == 200 and fakes["assistant"].calls == 3


def test_the_upload_and_ingest_endpoints_are_limited_separately():
    settings = make_settings(upload_rate_limit_per_minute=2, ingest_rate_limit_per_minute=1, assistant_rate_limit_per_minute=1)
    client, _, fakes = build(settings)
    post_upload = lambda: client.post(UPLOAD_URL, content=PDF, headers={"Content-Type": "application/pdf"})  # noqa: E731
    assert [post_upload().status_code, post_upload().status_code] == [409, 409]  # the fake refuses after the limit check
    third = post_upload()
    assert third.status_code == 429 and third.json()["error"]["code"] == "rate_limited" and fakes["upload"].calls == 2
    assert client.post("/api/documents/abc/ingest").status_code == 400  # ingest has its own budget (fake: ValidationFailed)
    blocked = client.post("/api/documents/abc/ingest")
    assert blocked.status_code == 429 and fakes["ingest"].calls == 1
    assert client.post("/api/assistant/ask", json={"question": "q"}).status_code == 200  # untouched by the others


def test_requests_refused_for_host_or_origin_do_not_use_up_the_budget():
    client, _, fakes = build(make_settings(assistant_rate_limit_per_minute=1))
    for _ in range(5):
        assert client.post("/api/assistant/ask", json={"question": "q"}, headers={"Origin": "http://evil.example"}).status_code == 403
        assert client.post("/api/assistant/ask", json={"question": "q"}, headers={"Host": "evil.example"}).status_code == 403
    assert client.post("/api/assistant/ask", json={"question": "q"}).status_code == 200
    assert fakes["assistant"].calls == 1


def test_reads_are_not_limited():
    client, _, _ = build(make_settings(assistant_rate_limit_per_minute=1, upload_rate_limit_per_minute=1, ingest_rate_limit_per_minute=1))
    assert all(client.get("/api/nope").status_code == 404 for _ in range(30))


def test_rate_limit_settings_defaults_environment_and_bounds():
    from app.utils.exceptions import ConfigurationError

    defaults = make_settings()
    assert (defaults.assistant_rate_limit_per_minute, defaults.upload_rate_limit_per_minute,
            defaults.ingest_rate_limit_per_minute, defaults.upload_max_concurrent) == (10, 5, 5, 2)
    base = {"S3_BUCKET_NAME": "bucket-name", "BEDROCK_KNOWLEDGE_BASE_ID": "KB", "BEDROCK_DATA_SOURCE_ID": "DS",
            "AWS_CONTEXT_AGENT_CONTEXT_ID": "ac-1", "AWS_CONTEXT_CONNECTION_NAME": "c"}
    env = {**base, "ASSISTANT_RATE_LIMIT_PER_MINUTE": "20", "UPLOAD_RATE_LIMIT_PER_MINUTE": "3",
           "INGEST_RATE_LIMIT_PER_MINUTE": "4", "UPLOAD_MAX_CONCURRENT": "1"}
    settings = build_settings(env_file=None, environ=env)
    assert (settings.assistant_rate_limit_per_minute, settings.upload_rate_limit_per_minute,
            settings.ingest_rate_limit_per_minute, settings.upload_max_concurrent) == (20, 3, 4, 1)
    for name, bad in [("ASSISTANT_RATE_LIMIT_PER_MINUTE", "0"), ("ASSISTANT_RATE_LIMIT_PER_MINUTE", "121"),
                      ("UPLOAD_RATE_LIMIT_PER_MINUTE", "61"), ("INGEST_RATE_LIMIT_PER_MINUTE", "-1"),
                      ("UPLOAD_MAX_CONCURRENT", "0"), ("UPLOAD_MAX_CONCURRENT", "6"), ("UPLOAD_MAX_CONCURRENT", "many")]:
        with pytest.raises(ConfigurationError, match=name):
            build_settings(env_file=None, environ={**base, name: bad})


def test_the_new_settings_are_documented_in_env_example_as_comments_only():
    from pathlib import Path

    text = (Path(__file__).resolve().parent.parent / ".env.example").read_text(encoding="utf-8")
    for name in ("ASSISTANT_RATE_LIMIT_PER_MINUTE", "UPLOAD_RATE_LIMIT_PER_MINUTE", "INGEST_RATE_LIMIT_PER_MINUTE", "UPLOAD_MAX_CONCURRENT"):
        assert f"# {name}=" in text


# =========================================================================== #
# 7. Concurrent uploads
# =========================================================================== #
def test_the_third_concurrent_upload_is_refused_at_once_and_slots_are_released():
    limits = RateLimits(make_settings(upload_max_concurrent=2))
    with limits.upload_slot():
        with limits.upload_slot():
            with pytest.raises(UploadBusy) as caught:
                with limits.upload_slot():
                    pytest.fail("a third slot was handed out")
            assert caught.value.status_code == 429 and caught.value.code == "upload_busy"
            assert caught.value.details["max_concurrent"] == 2
    with limits.upload_slot():  # both released
        pass


def test_a_slot_is_released_when_the_body_fails():
    limits = RateLimits(make_settings(upload_max_concurrent=1))
    with pytest.raises(RuntimeError):
        with limits.upload_slot():
            raise RuntimeError("boom")
    with limits.upload_slot():
        pass


def test_the_upload_endpoint_refuses_while_every_slot_is_taken_and_recovers_afterwards():
    client, app, fakes = build(make_settings(upload_max_concurrent=1))
    with app.state.limits.upload_slot():
        busy = client.post(UPLOAD_URL, content=PDF, headers={"Content-Type": "application/pdf"})
        assert busy.status_code == 429 and busy.json()["error"]["code"] == "upload_busy"
        assert busy.headers["retry-after"] == "5"
        assert fakes["upload"].calls == 0
    after = client.post(UPLOAD_URL, content=PDF, headers={"Content-Type": "application/pdf"})
    assert after.status_code == 409 and fakes["upload"].calls == 1  # reached the service: the slot was free again
    again = client.post(UPLOAD_URL, content=PDF, headers={"Content-Type": "application/pdf"})
    assert again.status_code == 409  # and was released after the failed upload


def test_cheap_refusals_do_not_need_a_slot():
    client, app, _ = build(make_settings(upload_max_concurrent=1))
    with app.state.limits.upload_slot():
        assert client.post(UPLOAD_URL, content=PDF, headers={"Content-Type": "text/plain"}).status_code == 415
        too_big = client.post(UPLOAD_URL, content=PDF, headers={"Content-Type": "application/pdf", "Content-Length": str(10**9)})
        assert too_big.status_code in (413, 400)


def test_the_size_limit_and_content_type_checks_are_unchanged():
    client, _, fakes = build()
    assert client.post(UPLOAD_URL, content=b"", headers={"Content-Type": "application/pdf"}).status_code == 400
    assert client.post(UPLOAD_URL, content=PDF, headers={"Content-Type": "application/json"}).status_code == 415
    assert fakes["upload"].calls == 0


# =========================================================================== #
# 8. Safe error messages, masked account id, logging
# =========================================================================== #
def _client_error(code: str, message: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}, "ResponseMetadata": {"HTTPStatusCode": 400, "RequestId": "REQ-123"}}, "Retrieve")


def test_an_unknown_aws_error_returns_only_its_code_and_logs_the_aws_wording(caplog):
    secret_text = "role arn:aws:iam::111122223333:role/finance-admin is not allowed; bucket private-name"
    with caplog.at_level(logging.WARNING, logger="finance_intelligence.aws"):
        result = translate_aws_error(_client_error("ValidationException", secret_text), "Retrieve")
    assert result.status_code == 502
    assert result.details["aws_error_code"] == "ValidationException"
    assert "ValidationException" in result.message
    for leaked in ("111122223333", "finance-admin", "private-name", "role"):
        assert leaked not in result.message
    assert "backend log" in result.message
    logged = caplog.text
    assert "code=ValidationException" in logged and "request_id=REQ-123" in logged and "Retrieve" in logged


def test_the_aws_message_is_shortened_and_stripped_of_control_characters_in_the_log(caplog):
    with caplog.at_level(logging.WARNING, logger="finance_intelligence.aws"):
        translate_aws_error(_client_error("InternalFailure", "line1\nFAKE LOG LINE\x00" + "x" * 1000), "Retrieve")
    record = [r for r in caplog.records if r.name == "finance_intelligence.aws"][0]
    assert "\n" not in record.getMessage() and "\x00" not in record.getMessage()
    assert len(record.getMessage()) < 450


def test_an_unknown_aws_error_through_a_route_is_a_generic_502():
    app = create_app(make_settings())
    router = APIRouter()

    @router.get("/boom")
    def boom():
        raise _client_error("ValidationException", "account 111122223333 secret-detail")

    app.include_router(router)
    response = local_test_client(app, raise_server_exceptions=False).get("/boom")
    assert response.status_code == 502
    assert "111122223333" not in response.text and "secret-detail" not in response.text
    assert response.json()["error"]["details"]["aws_error_code"] == "ValidationException"


def test_access_denied_and_credential_messages_never_include_the_aws_text():
    denied = translate_aws_error(_client_error("AccessDeniedException", "User: arn:aws:sts::111122223333:assumed-role/x is not authorized"), "Retrieve")
    assert "111122223333" not in denied.message and "assumed-role" not in denied.message
    expired = translate_aws_error(_client_error("ExpiredToken", "token FQoGZXIvYXdz-secret"), "Retrieve")
    assert "FQoGZXIvYXdz" not in expired.message


def test_mask_account_id():
    assert mask_account_id("111122223333") == "********3333"
    assert mask_account_id(None) is None
    assert mask_account_id("abc") == "************"
    assert mask_account_id("12") == "************"


def test_the_account_id_is_masked_in_every_serialisation_but_kept_on_the_object():
    from datetime import datetime, timezone

    health = AwsHealth(status="ok", account_id="111122223333", services={}, checked_at=datetime.now(timezone.utc))
    assert health.account_id == "111122223333"  # only the API output is masked
    assert health.model_dump()["account_id"] == "********3333"
    assert "111122223333" not in health.model_dump_json()


def test_a_refused_request_is_logged_without_secrets(caplog):
    app = create_app(make_settings())
    with caplog.at_level(logging.INFO, logger="finance_intelligence.security"):
        asgi(app, method="POST", path="/api/assistant/ask",
             headers=[("host", "evil.example"), ("authorization", "Bearer SECRET-TOKEN-123"), ("cookie", "session=SECRET-COOKIE"),
                      ("x-amz-security-token", "SECRET-AWS-TOKEN")])
    text = caplog.text
    assert "reason=host_header" in text and "/api/assistant/ask" in text
    for secret in ("SECRET-TOKEN-123", "SECRET-COOKIE", "SECRET-AWS-TOKEN", "Bearer"):
        assert secret not in text


def test_the_log_of_a_refused_request_has_no_query_string_and_no_control_characters(caplog):
    app = create_app(make_settings())
    scope_headers = [("host", "evil.example\r\nINJECTED LINE")]
    with caplog.at_level(logging.INFO, logger="finance_intelligence.security"):
        asgi(app, path="/api/documents/upload", headers=scope_headers)
    assert "\r" not in caplog.text and "INJECTED LINE\n" not in caplog.text
    assert "filename=" not in caplog.text


def test_logging_is_configured_once_at_info_level_for_the_application_only():
    configure_logging()
    configure_logging()
    logger = logging.getLogger("finance_intelligence")
    assert logger.level == logging.INFO
    assert len([h for h in logger.handlers if isinstance(h, logging.StreamHandler)]) <= 1
    assert logging.getLogger("botocore").level != logging.DEBUG and logging.getLogger("urllib3").level != logging.DEBUG


# =========================================================================== #
# 9. The AWS write allowlist must not move
# =========================================================================== #
def test_the_approved_writes_are_exactly_put_object_delete_object_and_start_ingestion_job():
    # DeleteObject is only usable for ONE object inside the configured bucket and prefix, and only when
    # DOCUMENT_DELETION_ENABLED=true (see tests/test_read_only_guard.py and tests/test_deletion.py).
    assert {k: set(v) for k, v in APPROVED_WRITE_OPERATIONS.items()} == {"s3": {"PutObject", "DeleteObject"}, "bedrock-agent": {"StartIngestionJob"}, "context": {"CreateChangeSet", "AcceptCurationProposal", "RejectCurationProposal"}}


def test_no_other_write_style_operation_is_on_the_read_allowlist():
    writes = ("Put", "Delete", "Create", "Update", "Start", "Stop", "Copy", "Restore", "Associate", "Disassociate", "Tag", "Untag", "Publish")
    for service, operations in READ_ONLY_OPERATIONS.items():
        for operation in operations:
            assert not operation.startswith(writes), f"{service}.{operation}"


@pytest.mark.parametrize(
    "service,method,params",
    [
        ("s3", "delete_object", {"Bucket": "b", "Key": "k"}),
        ("s3", "delete_bucket", {"Bucket": "b"}),
        ("s3", "copy_object", {"Bucket": "b", "Key": "k", "CopySource": "b/k2"}),
        ("s3", "put_bucket_policy", {"Bucket": "b", "Policy": "{}"}),
        ("s3", "put_object_acl", {"Bucket": "b", "Key": "k", "ACL": "public-read"}),
        ("bedrock_agent", "delete_knowledge_base", {"knowledgeBaseId": "KBTEST0001"}),
        ("bedrock_agent", "delete_data_source", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001"}),
        ("bedrock_agent", "update_data_source", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001", "name": "x",
                                                  "dataSourceConfiguration": {"type": "S3", "s3Configuration": {"bucketArn": "arn:aws:s3:::b"}}}),
        ("bedrock_agent", "create_knowledge_base", {"name": "x", "roleArn": "arn:aws:iam::111122223333:role/r", "knowledgeBaseConfiguration": {"type": "VECTOR"}}),
        ("context", "delete_agent_context", {"agentContextId": "ac-test"}),
    ],
)
def test_other_write_operations_stay_blocked_through_the_applications_own_clients(service, method, params):
    clients = make_clients(make_settings())
    client = getattr(clients, service)
    if not hasattr(client, method):
        pytest.skip(f"{service} has no {method} in this SDK version")
    with pytest.raises(ReadOnlyViolation):
        getattr(client, method)(**params)


def test_the_test_client_helper_presents_itself_like_the_local_browser():
    assert LOCAL_BASE_URL == "http://127.0.0.1:8000" and LOCAL_CLIENT[0] == "127.0.0.1"
    client = local_test_client(create_app(make_settings()))
    assert isinstance(client, TestClient) and client.get("/").status_code == 200


# =========================================================================== #
# 10. The launcher
# =========================================================================== #
def test_the_launcher_always_binds_loopback_and_never_trusts_forwarding_headers(monkeypatch):
    import run_local

    seen: dict = {}
    monkeypatch.setattr(run_local.uvicorn, "run", lambda *args, **kwargs: seen.update(args=args, **kwargs))
    run_local.main([])
    assert seen["host"] == "127.0.0.1" and seen["port"] == 8000 and seen["reload"] is False
    assert seen["proxy_headers"] is False and seen["server_header"] is False and seen["args"] == ("app.main:app",)
    run_local.main(["--reload", "--port", "8001"])
    assert seen["host"] == "127.0.0.1" and seen["port"] == 8001 and seen["reload"] is True and seen["reload_dirs"] == ["app"]


def test_the_launcher_has_no_option_to_change_the_host():
    import run_local

    with pytest.raises(SystemExit):
        run_local.main(["--host", "0.0.0.0"])
