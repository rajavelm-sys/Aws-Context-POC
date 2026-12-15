"""AWS client factory tests. No AWS call is made: creating a client only loads the local service model."""

import pytest

from app.aws.aws_clients import AwsClients
from app.config import Settings


@pytest.fixture()
def clients() -> AwsClients:
    settings = Settings(
        s3_bucket_name="test-finance-bucket",
        s3_prefix="test-prefix/",
        bedrock_knowledge_base_id="KBTEST0001",
        bedrock_data_source_id="DSTEST0001",
        aws_context_agent_context_id="ac-test-context",
        aws_context_connection_name="test-connection",
    )
    return AwsClients(settings)


def test_every_required_service_client_can_be_created(clients):
    names = {
        "s3": clients.s3,
        "bedrock-agent-runtime": clients.bedrock_agent_runtime,
        "bedrock-agent": clients.bedrock_agent,
        "context": clients.context,
        "sts": clients.sts,
    }
    for expected, client in names.items():
        assert client.meta.service_model.service_name == expected
        assert client.meta.region_name == "us-east-1"


def test_clients_are_cached(clients):
    assert clients.s3 is clients.s3
    assert clients.context is clients.context


def test_s3_client_signs_with_sigv4(clients):
    assert clients.s3.meta.config.signature_version == "s3v4"


def test_context_client_exposes_the_search_and_traverse_operations(clients):
    operations = set(clients.context.meta.service_model.operation_names)
    assert {"SearchAgentContext", "TraverseAgentContext", "GetAgentContext"} <= operations


def test_bedrock_runtime_client_exposes_retrieval_operations(clients):
    operations = set(clients.bedrock_agent_runtime.meta.service_model.operation_names)
    assert {"Retrieve", "AgenticRetrieveStream"} <= operations


def test_unit_tests_cannot_use_real_credentials(clients):
    """The autouse fixture in conftest.py removes every credential source."""
    assert clients._session.get_credentials() is None
