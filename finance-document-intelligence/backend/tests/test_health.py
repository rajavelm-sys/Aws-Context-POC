"""Health endpoint: local configuration plus live, read-only AWS availability checks (stubbed)."""

import time
from datetime import datetime

from app.dependencies import provide_health_service
from app.services.health_service import HealthService
from app.utils.cache import TTLCache
from tests.helpers import BUCKET, CONTEXT_ID, KB_ID, PREFIX, agent_context_response, app_with, make_clients, make_settings, s3_list_response, stub


def kb_response(status="ACTIVE"):
    return {
        "knowledgeBase": {
            "knowledgeBaseId": KB_ID, "name": "kb", "knowledgeBaseArn": f"arn:aws:bedrock:us-east-1:111122223333:knowledge-base/{KB_ID}",
            "roleArn": "arn:aws:iam::111122223333:role/x", "knowledgeBaseConfiguration": {"type": "MANAGED"},
            "status": status, "createdAt": datetime(2030, 1, 1), "updatedAt": datetime(2030, 1, 1),
        }
    }


def make_health(*, sts=True, s3=True, kb="ACTIVE", context="ACTIVE", **kwargs):
    """A HealthService over stubbed clients. Pass False / an error spec to make a check fail."""
    settings = make_settings()
    clients = make_clients(settings)
    stubs = {name: stub(getattr(clients, name)) for name in ("sts", "s3", "bedrock_agent", "context")}
    if sts is True:
        stubs["sts"].add_response("get_caller_identity", {"UserId": "u", "Account": "111122223333", "Arn": "arn:aws:sts::111122223333:assumed-role/Test/x"})
    else:
        stubs["sts"].add_client_error("get_caller_identity", service_error_code=sts, service_message="The security token is expired", http_status_code=403)
    if s3 is True:
        stubs["s3"].add_response("list_objects_v2", s3_list_response([f"{PREFIX}a.pdf"]), {"Bucket": BUCKET, "Prefix": PREFIX, "MaxKeys": 1})
    else:
        stubs["s3"].add_client_error("list_objects_v2", service_error_code=s3, service_message="Access Denied", http_status_code=403)
    if kb:
        stubs["bedrock_agent"].add_response("get_knowledge_base", kb_response(kb), {"knowledgeBaseId": KB_ID})
    else:
        stubs["bedrock_agent"].add_client_error("get_knowledge_base", service_error_code="ResourceNotFoundException", service_message="gone", http_status_code=404)
    if context:
        stubs["context"].add_response("get_agent_context", agent_context_response(status=context), {"agentContextId": CONTEXT_ID})
    else:
        stubs["context"].add_client_error(
            "get_agent_context", service_error_code="AccessDeniedException",
            service_message="not authorized to perform: context:GetAgentContext on resource: arn:x", http_status_code=403,
        )
    return HealthService(clients, settings, **kwargs), stubs


# =========================================================================== #
# The service
# =========================================================================== #
def test_all_checks_pass():
    service, stubs = make_health()
    health = service.check()
    assert health.status == "ok" and health.account_id == "111122223333" and health.cached is False
    assert set(health.services) == {"credentials", "s3", "knowledge_base", "agent_context"}
    assert all(s.status == "ok" for s in health.services.values())
    assert health.services["knowledge_base"].detail == "MANAGED knowledge base, ACTIVE"
    assert all(s.latency_ms is not None for s in health.services.values())
    for s in stubs.values():
        s.assert_no_pending_responses()


def test_a_denied_service_degrades_the_status_and_names_the_missing_permission():
    service, _ = make_health(context=None)
    health = service.check()
    assert health.status == "degraded"
    assert health.services["agent_context"].status == "error"
    assert health.services["agent_context"].error_code == "aws_access_denied"
    assert "context:GetAgentContext" in health.services["agent_context"].detail
    assert health.services["s3"].status == "ok"  # the other checks are unaffected


def test_expired_credentials_are_reported_with_the_fix():
    service, _ = make_health(sts="ExpiredToken")
    health = service.check()
    assert health.services["credentials"].error_code == "aws_credentials_unavailable"
    assert "aws login" in health.services["credentials"].detail
    assert health.account_id is None and health.status == "degraded"


def test_a_knowledge_base_that_is_not_active_is_an_error():
    service, _ = make_health(kb="UPDATING")
    health = service.check()
    assert health.services["knowledge_base"].status == "error"
    assert "UPDATING" in health.services["knowledge_base"].detail


def test_an_agent_context_that_is_not_active_is_an_error():
    service, _ = make_health(context="CREATING")
    assert service.check().services["agent_context"].status == "error"


def test_a_missing_knowledge_base_is_reported_as_not_found():
    service, _ = make_health(kb=None)
    health = service.check()
    assert health.services["knowledge_base"].error_code == "not_found"


def test_the_result_is_cached_and_refresh_forces_a_new_check():
    service, stubs = make_health(cache=TTLCache(30))
    first = service.check()
    second = service.check()  # no further responses are queued: a real check would fail
    assert (first.cached, second.cached) == (False, True)
    assert second.checked_at == first.checked_at
    stubs["sts"].add_response("get_caller_identity", {"UserId": "u", "Account": "111122223333", "Arn": "arn:aws:sts::111122223333:assumed-role/Test/x"})
    stubs["s3"].add_response("list_objects_v2", s3_list_response([]))
    stubs["bedrock_agent"].add_response("get_knowledge_base", kb_response())
    stubs["context"].add_response("get_agent_context", agent_context_response())
    third = service.check(refresh=True)
    assert third.cached is False and third.status == "ok"
    # The four responses queued above were consumed: a real new check ran (timestamps cannot show it,
    # because the Windows clock can return the same value for consecutive calls).
    for stub_ in stubs.values():
        stub_.assert_no_pending_responses()


def test_a_check_that_hangs_is_reported_as_a_timeout_and_does_not_block_the_response():
    settings = make_settings()
    clients = make_clients(settings)
    for name in ("sts", "bedrock_agent", "context"):
        client = getattr(clients, name)
        s = stub(client)
        if name == "sts":
            s.add_response("get_caller_identity", {"UserId": "u", "Account": "111122223333", "Arn": "arn:aws:sts::111122223333:assumed-role/T/x"})
        elif name == "bedrock_agent":
            s.add_response("get_knowledge_base", kb_response())
        else:
            s.add_response("get_agent_context", agent_context_response())

    def slow(**_):
        time.sleep(2)
        return {}

    clients.s3.list_objects_v2 = slow  # the S3 check never returns within the limit
    service = HealthService(clients, settings, timeout_seconds=0.3)
    started = time.monotonic()
    health = service.check()
    assert time.monotonic() - started < 1.5
    assert health.services["s3"].status == "error" and health.services["s3"].error_code == "aws_timeout"
    assert health.services["credentials"].status == "ok"
    assert health.status == "degraded"


def test_health_checks_make_only_cheap_calls():
    """Exactly four calls: identity, one S3 list, and two get-status calls. No retrieval, search, model or document read."""
    service, _ = make_health()
    settings = make_settings()
    seen: list[str] = []
    for client in (service._clients.sts, service._clients.s3, service._clients.bedrock_agent, service._clients.context,
                   service._clients.bedrock_agent_runtime):
        service_name = client.meta.service_model.service_name
        client.meta.events.register(
            "before-parameter-build", lambda model, _service=service_name, **_: seen.append(f"{_service}.{model.name}")
        )
    service.check()
    assert sorted(seen) == ["bedrock-agent.GetKnowledgeBase", "context.GetAgentContext", "s3.ListObjectsV2", "sts.GetCallerIdentity"]
    assert settings.s3_bucket_name == BUCKET


# =========================================================================== #
# The endpoint
# =========================================================================== #
def test_health_reports_status_region_configuration_and_aws_services():
    service, _ = make_health()
    client = app_with({provide_health_service: service})
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "finance-document-intelligence"
    assert body["region"] == "us-east-1"
    assert datetime.fromisoformat(body["timestamp"].replace("Z", "+00:00"))
    config = body["aws_configuration"]
    assert config["status"] == "complete"
    assert config["s3_bucket"] == "test-finance-bucket" and config["s3_prefix"] == "test-prefix/"
    assert config["knowledge_base_id"] == "KBTEST0001" and config["data_source_id"] == "DSTEST0001"
    assert config["agent_context_id"] == "ac-test-context" and config["context_connection"] == "test-connection"
    assert body["aws"]["account_id"] == "********3333"  # masked: only the last four digits leave the backend
    assert "111122223333" not in response.text
    assert {k: v["status"] for k, v in body["aws"]["services"].items()} == {
        "credentials": "ok", "s3": "ok", "knowledge_base": "ok", "agent_context": "ok",
    }


def test_health_is_200_and_degraded_when_aws_has_a_problem():
    service, _ = make_health(s3="AccessDenied")
    response = app_with({provide_health_service: service}).get("/api/health")
    assert response.status_code == 200  # the API itself is up; the problem is reported in the body
    assert response.json()["status"] == "degraded"
    assert response.json()["aws"]["services"]["s3"]["error_code"] == "aws_access_denied"


def test_health_never_exposes_credentials():
    service, _ = make_health()
    text = app_with({provide_health_service: service}).get("/api/health").text.lower()
    for forbidden in ("akia", "secret", "token", "fake-secret-for-offline-tests", "password"):
        assert forbidden not in text


def test_health_refresh_parameter_bypasses_the_cache():
    service, stubs = make_health(cache=TTLCache(30))
    client = app_with({provide_health_service: service})
    assert client.get("/api/health").json()["aws"]["cached"] is False
    assert client.get("/api/health").json()["aws"]["cached"] is True
    stubs["sts"].add_response("get_caller_identity", {"UserId": "u", "Account": "111122223333", "Arn": "arn:aws:sts::111122223333:assumed-role/T/x"})
    stubs["s3"].add_response("list_objects_v2", s3_list_response([]))
    stubs["bedrock_agent"].add_response("get_knowledge_base", kb_response())
    stubs["context"].add_response("get_agent_context", agent_context_response())
    assert client.get("/api/health?refresh=true").json()["aws"]["cached"] is False


def test_the_default_app_without_credentials_still_answers_health_with_a_clear_error(client):
    """No override and no credentials: every AWS check fails fast, and the endpoint still returns 200."""
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["aws"]["services"]["credentials"]["error_code"] == "aws_credentials_unavailable"
    assert body["aws_configuration"]["status"] == "complete"


def test_root_points_to_docs_and_health(client):
    body = client.get("/").json()
    assert body["docs"] == "/docs" and body["health"] == "/api/health"


def test_swagger_and_openapi_are_served_with_every_endpoint(client):
    assert client.get("/docs").status_code == 200
    paths = set(client.get("/openapi.json").json()["paths"])
    assert {
        "/api/health", "/api/dashboard/overview", "/api/documents", "/api/documents/{document_id}",
        "/api/documents/{document_id}/preview", "/api/invoices", "/api/invoices/{invoice_number}",
        "/api/assistant/ask", "/api/graph",
    } <= paths
