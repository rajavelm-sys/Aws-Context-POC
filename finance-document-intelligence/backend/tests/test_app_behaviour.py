"""Cross-cutting behaviour: CORS, staged endpoints, error envelope."""

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from app.main import create_app
from app.utils.exceptions import AccessDenied
from tests.helpers import local_test_client

ALLOWED_ORIGIN = "http://localhost:5173"

DATA_GETS = [
    "/api/dashboard/overview",
    "/api/documents",
    "/api/invoices",
    "/api/invoices/INV-1",
    "/api/graph",
]


# ------------------------------- CORS --------------------------------------- #
def test_cors_allows_the_configured_frontend_origin(client):
    response = client.get("/api/health", headers={"Origin": ALLOWED_ORIGIN})
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert "access-control-allow-credentials" not in response.headers


def test_cors_allows_the_loopback_twin_of_the_origin(client):
    response = client.get("/api/health", headers={"Origin": "http://127.0.0.1:5173"})
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"


def test_cors_preflight_for_post_is_accepted(client):
    response = client.options(
        "/api/assistant/ask",
        headers={
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert "POST" in response.headers["access-control-allow-methods"]


@pytest.mark.parametrize("origin", ["http://evil.example", "http://localhost:3000", "https://localhost:5173"])
def test_cors_does_not_allow_other_origins(client, origin):
    response = client.get("/api/health", headers={"Origin": origin})
    assert "access-control-allow-origin" not in response.headers


def test_cors_does_not_allow_destructive_methods(client):
    response = client.options(
        "/api/documents",
        headers={"Origin": ALLOWED_ORIGIN, "Access-Control-Request-Method": "DELETE"},
    )
    assert response.status_code == 400


# ---------- without AWS credentials, endpoints fail clearly and never fabricate data ---------- #
@pytest.mark.parametrize("path", DATA_GETS)
def test_data_endpoints_return_a_clear_503_and_no_data_when_credentials_are_missing(client, path):
    response = client.get(path)
    assert response.status_code == 503
    assert set(response.json()) == {"error"}  # nothing but the error envelope: no placeholder records
    assert response.json()["error"]["code"] == "aws_credentials_unavailable"
    assert "aws login" in response.json()["error"]["message"]


def test_document_endpoints_with_a_valid_id_also_fail_clearly_without_credentials(client):
    from app.utils.validators import encode_document_id

    document_id = encode_document_id("test-prefix/invoices/INV-A.pdf")
    for path in (f"/api/documents/{document_id}", f"/api/documents/{document_id}/preview"):
        response = client.get(path)
        assert response.status_code == 503 and response.json()["error"]["code"] == "aws_credentials_unavailable"


def test_ask_endpoint_fails_clearly_without_credentials(client):
    response = client.post("/api/assistant/ask", json={"question": "What is the total outstanding amount?"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "aws_credentials_unavailable"


@pytest.mark.parametrize("body", [{}, {"question": ""}, {"question": "   "}, {"question": "x" * 2001}, {"q": "hi"}])
def test_ask_rejects_invalid_requests_before_anything_else(client, body):
    response = client.post("/api/assistant/ask", json=body)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"]["problems"], "the offending field should be reported"


def test_validation_errors_do_not_echo_the_submitted_text(client):
    response = client.post("/api/assistant/ask", json={"question": "   ", "note": "private-text-123"})
    assert "private-text-123" not in response.text


def test_builtin_http_errors_use_the_same_error_envelope(client):
    not_found = client.get("/api/does-not-exist")
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "http_404"

    wrong_method = client.delete("/api/documents")
    assert wrong_method.status_code == 405
    assert wrong_method.json()["error"]["code"] == "http_405"
    assert "allow" in wrong_method.headers


def test_only_get_and_post_are_exposed(client):
    for method in ("put", "patch", "delete"):
        for path in ("/api/documents", "/api/graph", "/api/assistant/ask"):
            assert getattr(client, method)(path).status_code == 405


# ------------------------------ error envelope -------------------------------- #
def _app_with_failing_route(exception: Exception) -> TestClient:
    app = create_app()
    router = APIRouter()

    @router.get("/boom")
    def boom():
        raise exception

    app.include_router(router)
    return local_test_client(app, raise_server_exceptions=False)


def test_app_errors_use_the_error_envelope():
    client = _app_with_failing_route(
        AccessDenied("Access denied for AWS operation 'Retrieve'.", details={"operation": "Retrieve"})
    )
    response = client.get("/boom")
    assert response.status_code == 403
    assert response.json() == {
        "error": {
            "code": "aws_access_denied",
            "message": "Access denied for AWS operation 'Retrieve'.",
            "details": {"operation": "Retrieve"},
        }
    }


def test_botocore_client_errors_escaping_a_route_are_translated():
    from botocore.exceptions import ClientError

    error = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "not authorized to perform: bedrock:Retrieve on x"}},
        "Retrieve",
    )
    response = _app_with_failing_route(error).get("/boom")
    assert response.status_code == 403
    body = response.json()["error"]
    assert body["details"]["missing_permission"] == "bedrock:Retrieve"


def test_unexpected_errors_return_500_without_leaking_details():
    response = _app_with_failing_route(RuntimeError("database password is hunter2")).get("/boom")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "hunter2" not in response.text


def test_unexpected_errors_still_carry_cors_headers_so_the_browser_sees_the_real_status():
    response = _app_with_failing_route(RuntimeError("kaboom")).get("/boom", headers={"Origin": ALLOWED_ORIGIN})
    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
