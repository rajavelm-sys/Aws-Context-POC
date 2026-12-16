"""The new Agent Context: the id is read from configuration only, every Context call uses it, and a context that cannot answer says why."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import dependencies
from app.config import BACKEND_DIR
from app.schemas.context_readiness import ReadinessState
from app.services.aws_context_retrieval import AwsContextRetrieval
from app.services.context_readiness import ContextNotReady, ContextReadinessService
from tests.helpers import app_with, install_stream, make_clients, make_settings, stub

NEW_ID = "ac-d318c6d551fd4834a2fc66c68cea1c24"  # the id AWS lists for finance-document-agent-context-v2
TYPED_ID = "ac-d318c6d551fd4834a2fc66c8eac1ca24"  # the id from the request: it does not exist (digits transposed)
OLD_ID = "ac-5c811f15419b42808e8f92eae30061f0"  # the deleted context
NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
CONNECTION = "conn-fad9837ca724412dad9e394abd478365"


def context_body(*, status="ACTIVE", region="us-east-1", connection=True, context_id=NEW_ID):
    body = {"id": context_id, "arn": f"arn:aws:context:{region}:106611079163:agent-context/{context_id}", "name": "finance-document-agent-context-v2", "status": status, "createdAt": NOW, "updatedAt": NOW, "encryptionConfig": {"encryptionMode": "AWS_OWNED"}}
    if connection:
        body["connectionMappings"] = [{"connectionId": f"arn:aws:context:{region}:106611079163:connection/{CONNECTION}", "ontologyMappings": [{"ontologyId": "arn:aws:context:us-east-1::ontology/enterprise"}], "type": "BEDROCK_KNOWLEDGE_BASE"}]
    return body


def connection_item(status="ACTIVE", connection_id=CONNECTION):
    return {"id": connection_id, "arn": f"arn:aws:context:us-east-1:106611079163:connection/{connection_id}", "name": "finance-document-connection", "type": "BEDROCK_KNOWLEDGE_BASE", "status": status, "createdAt": NOW, "updatedAt": NOW}


def change_set(generated_by="DATA_SOURCE_EXTRACTION", status="PUBLISHED"):
    return {"agentContextId": NEW_ID, "status": status, "createdAt": NOW, "updatedAt": NOW, "generatedBy": generated_by, "id": "cs-1"}


class Rig:
    """The real guarded Context client with Stubber: every request is checked against the service model, and an unexpected call fails."""

    def __init__(self, *, context_id=NEW_ID, region="us-east-1") -> None:
        self.settings = make_settings(aws_context_agent_context_id=context_id, aws_region=region)
        self.clients = make_clients(self.settings)
        self.stubber = stub(self.clients.context)
        self.clock = [0.0]
        self.service = ContextReadinessService(self.clients, self.settings, monotonic=lambda: self.clock[0])

    def get_context(self, body=None, context_id=NEW_ID):
        self.stubber.add_response("get_agent_context", body or context_body(context_id=context_id), {"agentContextId": context_id})

    def connections(self, status="ACTIVE", connection_id=CONNECTION):
        self.stubber.add_response("list_connections", {"items": [connection_item(status, connection_id)]})

    def published(self, extraction=1, ingestion=0):
        """The service asks for extraction change sets first, and for ingestion ones only when it found no extraction one."""
        for actor, count in (("DATA_SOURCE_EXTRACTION", extraction), ("DATA_SOURCE_INGESTION", ingestion)):
            self.stubber.add_response(
                "list_change_sets", {"items": [change_set(actor)] * count}, {"agentContextId": NEW_ID, "status": "PUBLISHED", "generatedBy": actor, "maxResults": 5}
            )
            if count:
                return

    def in_flight(self, pending=0):
        for status in ("PENDING", "DRAFT", "AUTHORIZED"):
            self.stubber.add_response(
                "list_change_sets", {"items": [change_set(status=status)] * (pending if status == "PENDING" else 0)}, {"agentContextId": NEW_ID, "status": status, "maxResults": 5}
            )

    def ready_calls(self):
        self.get_context()
        self.connections()
        self.published(1)


# --------------------------------------------------------------------------- #
# The checks
# --------------------------------------------------------------------------- #
def test_a_ready_context_passes_every_check_and_every_call_names_the_new_id():
    rig = Rig()
    rig.ready_calls()
    result = rig.service.check()
    assert result.ready and result.state is ReadinessState.READY and result.agent_context_id == NEW_ID and result.region == "us-east-1"
    assert [c.name for c in result.checks] == ["configured", "exists", "region", "active", "connection", "first_ingestion"] and all(c.ok for c in result.checks)
    assert result.connection_ids == [CONNECTION]
    rig.stubber.assert_no_pending_responses()  # the Stubber compared the agentContextId of every call with the new id


@pytest.mark.parametrize("value", ["", "ac-test", "REPLACE", "ac-REPLACE_WITH_THE_32_HEX_DIGITS_OF_YOUR_AGENT_CONTEXT_ID", NEW_ID.upper(), NEW_ID + "0"])
def test_an_id_that_is_not_an_agent_context_id_is_not_configured_and_nothing_is_called(value):
    rig = Rig()
    rig.service._settings = rig.settings.model_copy(update={"aws_context_agent_context_id": value})  # an empty id cannot be built through the validator
    result = rig.service.check()
    assert result.state is ReadinessState.NOT_CONFIGURED and "AWS_CONTEXT_AGENT_CONTEXT_ID" in result.message
    rig.stubber.assert_no_pending_responses()


def test_the_id_from_the_request_does_not_exist_and_the_message_says_to_compare_it_with_the_console():
    rig = Rig(context_id=TYPED_ID)
    rig.stubber.add_client_error("get_agent_context", service_error_code="ResourceNotFoundException", http_status_code=404, expected_params={"agentContextId": TYPED_ID})
    result = rig.service.check()
    assert result.state is ReadinessState.NOT_FOUND and TYPED_ID in result.message and "console" in result.message and "restart" in result.message


def test_the_deleted_context_is_not_found():
    rig = Rig(context_id=OLD_ID)
    rig.stubber.add_client_error("get_agent_context", service_error_code="ResourceNotFoundException", http_status_code=404)
    assert rig.service.check().state is ReadinessState.NOT_FOUND


def test_a_context_in_another_region_is_reported_with_the_region_to_use():
    rig = Rig()
    rig.get_context(context_body(region="eu-west-1"))
    result = rig.service.check()
    assert result.state is ReadinessState.WRONG_REGION and "eu-west-1" in result.message and "us-east-1" in result.message


def test_a_context_that_is_not_active_is_reported_with_its_status():
    rig = Rig()
    rig.get_context(context_body(status="CREATING"))
    result = rig.service.check()
    assert result.state is ReadinessState.NOT_ACTIVE and "CREATING" in result.message and result.agent_context_status == "CREATING"


def test_a_context_without_a_connection_is_reported():
    rig = Rig()
    rig.get_context(context_body(connection=False))
    assert rig.service.check().state is ReadinessState.NO_CONNECTION


@pytest.mark.parametrize("status", ["CREATING", "UPDATING", "DELETING", "FAILED"])
def test_a_connection_that_is_not_active_is_reported(status):
    rig = Rig()
    rig.get_context()
    rig.connections(status)
    result = rig.service.check()
    assert result.state is ReadinessState.CONNECTION_NOT_READY and status in result.message


def test_a_mapped_connection_that_is_missing_from_the_list_is_not_ready():
    rig = Rig()
    rig.get_context()
    rig.connections(connection_id="conn-someoneelse0000000000000000000000")
    assert rig.service.check().state is ReadinessState.CONNECTION_NOT_READY


def test_a_context_whose_first_ingestion_has_produced_nothing_says_the_graph_is_empty():
    rig = Rig()
    rig.get_context()
    rig.connections()
    rig.published(0, 0)
    rig.in_flight(0)
    result = rig.service.check()
    assert result.state is ReadinessState.NOT_INGESTED and not result.ready and "empty" in result.message and "Upload documents" in result.message
    assert result.published_extraction_change_sets == 0


def test_a_context_that_is_still_processing_says_so():
    rig = Rig()
    rig.get_context()
    rig.connections()
    rig.published(0, 0)
    rig.in_flight(pending=1)
    assert rig.service.check().state is ReadinessState.INGESTING


def test_a_published_ingestion_change_set_counts_as_the_first_ingestion():
    rig = Rig()
    rig.get_context()
    rig.connections()
    rig.published(0, 1)
    assert rig.service.check().ready


def test_an_aws_error_keeps_its_own_explanation_and_is_not_turned_into_not_ready():
    rig = Rig()
    rig.stubber.add_client_error("get_agent_context", service_error_code="AccessDeniedException", http_status_code=403)
    with pytest.raises(Exception) as caught:
        rig.service.check()
    assert getattr(caught.value, "code", "") == "aws_access_denied"


def test_a_ready_answer_is_remembered_briefly_and_a_not_ready_answer_for_less_time():
    rig = Rig()
    rig.ready_calls()
    rig.service.check()
    rig.service.check()  # no second AWS call: the Stubber has nothing queued, so one would fail
    rig.clock[0] = 61
    rig.ready_calls()
    assert rig.service.check().ready
    bad = Rig()
    bad.get_context(context_body(status="CREATING"))
    bad.service.check()
    bad.clock[0] = 11
    bad.get_context(context_body(status="CREATING"))
    assert not bad.service.check().ready
    bad.stubber.assert_no_pending_responses()


def test_changing_the_configured_id_is_noticed_at_once():
    rig = Rig()
    rig.ready_calls()
    rig.service.check()
    rig.service._settings = rig.settings.model_copy(update={"aws_context_agent_context_id": OLD_ID})
    rig.stubber.add_client_error("get_agent_context", service_error_code="ResourceNotFoundException", http_status_code=404, expected_params={"agentContextId": OLD_ID})
    assert rig.service.check().state is ReadinessState.NOT_FOUND


# --------------------------------------------------------------------------- #
# The retrieval uses the new id, and only when the context is ready
# --------------------------------------------------------------------------- #
FINAL = {"result": {"answer": "Nova Industrial Components invoiced 12,000.", "retrievedContext": [], "citations": []}}


def test_the_retrieval_request_carries_the_new_agent_context_id_and_keeps_the_stream_settings():
    rig = Rig()
    rig.ready_calls()
    calls: list[dict] = []
    install_stream(rig.clients.context, "agentic_retrieve_stream", "AgenticRetrieveStream", [FINAL], calls)
    result = AwsContextRetrieval(rig.clients, rig.settings, readiness=rig.service).retrieve("Who invoiced us?", [("earlier question", "earlier answer")], "conv-1")
    assert result.status == "success" and result.answer.startswith("Nova Industrial")
    (request,) = calls
    assert request["agentContextId"] == NEW_ID
    assert request["analysisConfiguration"] == {"emitTrace": "DISABLED"} and request["sessionId"] == "conv-1"
    assert [m["role"] for m in request["messages"]] == ["USER", "ASSISTANT", "USER"]  # the earlier turns are still sent


def test_a_context_that_is_not_ready_gets_a_clear_message_and_no_retrieval_is_sent():
    rig = Rig()
    rig.get_context()
    rig.connections()
    rig.published(0, 0)
    rig.in_flight(0)
    calls: list[dict] = []
    install_stream(rig.clients.context, "agentic_retrieve_stream", "AgenticRetrieveStream", [FINAL], calls)
    result = AwsContextRetrieval(rig.clients, rig.settings, readiness=rig.service).retrieve("Who invoiced us?", [], "conv-1")
    assert calls == []
    assert result.status == "error" and result.error.code == "context_not_ready" and result.answer is None
    assert "graph is empty" in result.message and result.error.details["state"] == "not_ingested"


def test_require_ready_raises_with_the_state_and_every_check():
    rig = Rig()
    rig.get_context(context_body(status="CREATING"))
    with pytest.raises(ContextNotReady) as caught:
        rig.service.require_ready()
    assert caught.value.details["state"] == "not_active" and len(caught.value.details["checks"]) == 4


def test_the_readiness_route_reports_the_state():
    rig = Rig()
    rig.get_context(context_body(status="CREATING"))
    client = app_with({dependencies.provide_context_readiness: rig.service})
    body = client.get("/api/context/readiness").json()
    assert body["ready"] is False and body["state"] == "not_active" and body["agent_context_id"] == NEW_ID
    assert client.get("/api/context/readiness").headers["cache-control"] == "no-store"


# --------------------------------------------------------------------------- #
# Configuration: one place
# --------------------------------------------------------------------------- #
ID_PATTERN = re.compile(r"ac-[0-9a-f]{32}")


def test_no_source_file_hard_codes_an_agent_context_id():
    offenders = [str(path.relative_to(BACKEND_DIR)) for path in (BACKEND_DIR / "app").rglob("*.py") if ID_PATTERN.search(path.read_text(encoding="utf-8"))]
    assert offenders == []


def test_the_deleted_context_id_appears_nowhere_in_the_backend_code_or_example_configuration():
    for path in [*(BACKEND_DIR / "app").rglob("*.py"), BACKEND_DIR / ".env.example", *(BACKEND_DIR / "scripts").rglob("*.py")]:
        assert OLD_ID not in Path(path).read_text(encoding="utf-8"), path


def test_every_context_service_reads_the_id_from_settings(tmp_path):
    """The services take the id from Settings. Changing the setting changes every request, with no other place to edit."""
    settings = make_settings(aws_context_agent_context_id=NEW_ID)
    from app.aws.context_service import ContextService

    assert ContextService(SimpleNamespace(), settings).agent_context_id == NEW_ID
    assert make_settings(aws_context_agent_context_id=OLD_ID).aws_context_agent_context_id == OLD_ID
