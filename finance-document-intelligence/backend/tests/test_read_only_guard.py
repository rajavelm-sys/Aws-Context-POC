"""The SDK-level read-only guard must stop every write operation before anything is sent."""

import boto3
import pytest
from botocore.exceptions import NoCredentialsError

from app.aws.aws_clients import AwsClients
from app.aws.read_only_guard import APPROVED_WRITE_OPERATIONS, READ_ONLY_OPERATIONS, ReadOnlyViolation
from app.config import Settings

READ_PREFIXES = ("Get", "List", "Head", "Search", "Traverse", "Retrieve", "AgenticRetrieve")


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        s3_bucket_name="test-finance-bucket",
        s3_prefix="test-prefix/",
        bedrock_knowledge_base_id="KBTEST0001",
        bedrock_data_source_id="DSTEST0001",
        aws_context_agent_context_id="ac-test-context",
        aws_context_connection_name="test-connection",
    )


@pytest.fixture()
def clients(settings) -> AwsClients:
    """Clients with FAKE static credentials, so signing works offline and a leaked call could not succeed."""
    session = boto3.session.Session(
        aws_access_key_id="AKIAFAKEFAKEFAKEFAKE",
        aws_secret_access_key="fake-secret-for-offline-tests",
        region_name="us-east-1",
    )
    return AwsClients(settings, session=session)


@pytest.fixture()
def clients_without_credentials(settings) -> AwsClients:
    return AwsClients(settings)  # conftest removes every credential source


# ---------------------------------------------------------------------------- #
# The allowlist itself
# ---------------------------------------------------------------------------- #
def test_every_allowlisted_operation_exists_in_the_installed_sdk(clients):
    getters = {
        "s3": lambda: clients.s3,
        "sts": lambda: clients.sts,
        "bedrock-agent": lambda: clients.bedrock_agent,
        "bedrock-agent-runtime": lambda: clients.bedrock_agent_runtime,
        "context": lambda: clients.context,
    }
    assert set(getters) == set(READ_ONLY_OPERATIONS)
    for service, operations in READ_ONLY_OPERATIONS.items():
        known = set(getters[service]().meta.service_model.operation_names)
        assert operations <= known, f"{service}: unknown operations {sorted(operations - known)}"


EXPECTED_INVENTORY = {
    "sts": {"GetCallerIdentity"},
    "s3": {"ListObjectsV2", "HeadObject", "GetObject"},
    "bedrock-agent": {"GetKnowledgeBase", "GetDataSource", "ListIngestionJobs", "GetIngestionJob", "ListKnowledgeBaseDocuments"},
    "bedrock-agent-runtime": {"Retrieve", "AgenticRetrieveStream", "GetDocumentContent"},
    "context": {
        "GetAgentContext",
        "ListConnections",
        "ListOntologies",
        "GetOntology",
        "SearchAgentContext",
        "TraverseAgentContext",
        "ListChangeSets",
        "ListChangeSetOperations",
        "GetChangeSet",
        "ListCurationPolicies",
        "GetCurationPolicy",
        "ListCurationProposals",
        "GetCurationProposal",
        "AgenticRetrieveStream",
    },
}


def test_allowlist_is_exactly_the_reviewed_inventory():
    """Adding an AWS operation must be a deliberate change: this test has to be edited too."""
    assert {service: set(ops) for service, ops in READ_ONLY_OPERATIONS.items()} == EXPECTED_INVENTORY


EXPECTED_WRITES = {
    "s3": {"PutObject", "DeleteObject"},
    "bedrock-agent": {"StartIngestionJob"},
    "context": {"CreateChangeSet", "AcceptCurationProposal", "RejectCurationProposal"},
}


def test_the_approved_writes_are_exactly_the_reviewed_list():
    """A new write must be a deliberate change: this test, the IAM documentation and the guard are edited together."""
    assert {service: set(ops) for service, ops in APPROVED_WRITE_OPERATIONS.items()} == EXPECTED_WRITES


def test_every_approved_write_exists_in_the_installed_sdk(clients):
    getters = {"s3": lambda: clients.s3, "bedrock-agent": lambda: clients.bedrock_agent, "context": lambda: clients.context}
    assert set(getters) == set(APPROVED_WRITE_OPERATIONS)
    for service, operations in APPROVED_WRITE_OPERATIONS.items():
        assert operations <= set(getters[service]().meta.service_model.operation_names)


def test_no_operation_is_both_a_read_and_an_approved_write():
    for service, writes in APPROVED_WRITE_OPERATIONS.items():
        assert not (writes & READ_ONLY_OPERATIONS.get(service, frozenset()))


def test_allowlist_contains_only_read_style_operations():
    for service, operations in READ_ONLY_OPERATIONS.items():
        for operation in operations:
            assert operation.startswith(READ_PREFIXES), f"{service}.{operation} does not look like a read"


# ---------------------------------------------------------------------------- #
# Blocked operations
# ---------------------------------------------------------------------------- #
BLOCKED = [
    ("s3", "delete_object", {"Bucket": "b", "Key": "k"}),
    ("s3", "copy_object", {"Bucket": "b", "Key": "k", "CopySource": "b/other"}),
    ("s3", "put_bucket_policy", {"Bucket": "b", "Policy": "{}"}),
    ("s3", "put_public_access_block", {"Bucket": "b", "PublicAccessBlockConfiguration": {}}),
    ("s3", "put_bucket_acl", {"Bucket": "b", "ACL": "public-read"}),
    ("bedrock-agent", "create_knowledge_base", {}),
    # Next to the approved StartIngestionJob: nothing that stops a job, changes documents directly or changes configuration.
    ("bedrock-agent", "stop_ingestion_job", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001", "ingestionJobId": "ABCDEFGHIJ"}),
    ("bedrock-agent", "ingest_knowledge_base_documents", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001", "documents": []}),
    ("bedrock-agent", "delete_knowledge_base_documents", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001", "documentIdentifiers": []}),
    ("bedrock-agent", "update_data_source", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001"}),
    ("bedrock-agent", "create_data_source", {}),
    ("bedrock-agent", "delete_data_source", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001"}),
    ("bedrock-agent", "update_knowledge_base", {"knowledgeBaseId": "KBTEST0001"}),
    ("bedrock-agent", "get_knowledge_base_documents", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001", "documentIdentifiers": []}),
    ("s3", "put_object_acl", {"Bucket": "b", "Key": "k", "ACL": "public-read"}),
    ("s3", "put_object_tagging", {"Bucket": "b", "Key": "k", "Tagging": {"TagSet": []}}),
    ("s3", "create_multipart_upload", {"Bucket": "b", "Key": "k"}),
    ("s3", "restore_object", {"Bucket": "b", "Key": "k"}),
    ("bedrock-agent", "delete_knowledge_base", {"knowledgeBaseId": "KBTEST0001"}),
    ("bedrock-agent-runtime", "invoke_agent", {}),
    # Write-level in the IAM service reference, and unsupported for managed knowledge bases.
    (
        "bedrock-agent-runtime",
        "retrieve_and_generate",
        {"input": {"text": "x"}, "retrieveAndGenerateConfiguration": {"type": "KNOWLEDGE_BASE"}},
    ),
    ("context", "create_agent_context", {}),
    ("context", "update_agent_context", {"agentContextId": "ac-test-context"}),
    ("context", "delete_agent_context", {"agentContextId": "ac-test-context"}),
    ("context", "delete_ontology", {"ontologyId": "x"}),
    ("context", "put_resource_policy", {}),
    ("context", "start_task", {}),
    ("context", "put_trace", {}),
    ("context", "create_change_set", {}),
    ("context", "update_change_set", {"agentContextId": "ac-test-context", "changeSetId": "cs-1"}),
    ("context", "accept_curation_proposal", {}),
    ("context", "execute_sql", {}),  # not needed (Glue tables only), so deliberately not allowed
    # Read-level operations that the app does not use are blocked too. Context agentic retrieval would
    # store a trace unless emitTrace is explicitly DISABLED, and HeadBucket needs a prefix-less ListBucket.
    ("context", "agentic_retrieve", {"agentContextId": "ac-test-context", "messages": [{"role": "USER", "content": "x"}]}),
    # The streaming call is allowed ONLY with emitTrace=DISABLED: without it (or with ENABLED) AWS would store a trace.
    ("context", "agentic_retrieve_stream", {"agentContextId": "ac-test-context", "messages": [{"role": "USER", "content": "x"}]}),
    (
        "context",
        "agentic_retrieve_stream",
        {"agentContextId": "ac-test-context", "messages": [{"role": "USER", "content": "x"}], "analysisConfiguration": {"emitTrace": "ENABLED"}},
    ),
    ("context", "list_agent_contexts", {}),
    ("s3", "head_bucket", {"Bucket": "b"}),
    ("bedrock-agent", "list_data_sources", {"knowledgeBaseId": "KBTEST0001"}),
    ("sts", "assume_role", {"RoleArn": "arn:aws:iam::123456789012:role/x", "RoleSessionName": "s"}),
]


@pytest.mark.parametrize(("service", "method", "params"), BLOCKED)
def test_write_and_unlisted_operations_are_blocked_before_anything_is_sent(clients, service, method, params):
    client = {
        "s3": clients.s3,
        "sts": clients.sts,
        "bedrock-agent": clients.bedrock_agent,
        "bedrock-agent-runtime": clients.bedrock_agent_runtime,
        "context": clients.context,
    }[service]
    with pytest.raises(ReadOnlyViolation):
        getattr(client, method)(**params)


def test_a_blocked_call_is_stopped_even_with_invalid_parameters(clients):
    """The guard fires before parameter validation, so a malformed write is still a ReadOnlyViolation."""
    with pytest.raises(ReadOnlyViolation):
        clients.s3.delete_object()


def test_guard_error_names_the_service_and_operation(clients):
    with pytest.raises(ReadOnlyViolation) as info:
        clients.s3.delete_object(Bucket="b", Key="k")
    assert "s3.DeleteObject" in str(info.value)


# ---------------------------------------------------------------------------- #
# Allowed operations get past the guard
# ---------------------------------------------------------------------------- #
ALLOWED = [
    ("s3", "list_objects_v2", {"Bucket": "b"}),
    ("s3", "head_object", {"Bucket": "b", "Key": "k"}),
    ("s3", "get_object", {"Bucket": "b", "Key": "k"}),
    ("s3", "put_object", {"Bucket": "b", "Key": "k", "Body": b"x"}),  # the one approved write
    ("sts", "get_caller_identity", {}),
    ("bedrock-agent", "get_knowledge_base", {"knowledgeBaseId": "KBTEST0001"}),
    ("bedrock-agent", "list_ingestion_jobs", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001"}),
    ("bedrock-agent", "get_ingestion_job", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001", "ingestionJobId": "ABCDEFGHIJ"}),
    ("bedrock-agent", "list_knowledge_base_documents", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001"}),
    ("bedrock-agent", "start_ingestion_job", {"knowledgeBaseId": "KBTEST0001", "dataSourceId": "DSTEST0001"}),  # the approved write
    ("bedrock-agent-runtime", "retrieve", {"knowledgeBaseId": "KBTEST0001", "retrievalQuery": {"text": "x"}}),
    ("context", "get_agent_context", {"agentContextId": "ac-test-context"}),
    ("context", "list_change_sets", {"agentContextId": "ac-test-context", "status": "PUBLISHED"}),
    ("context", "list_change_set_operations", {"agentContextId": "ac-test-context", "changeSetId": "cs-1"}),
    ("context", "get_change_set", {"agentContextId": "ac-test-context", "changeSetId": "cs-1"}),
    ("context", "search_agent_context", {"agentContextId": "ac-test-context", "query": "x", "searchType": "AUTO"}),
    (
        "context",
        "agentic_retrieve_stream",
        {"agentContextId": "ac-test-context", "messages": [{"role": "USER", "content": "x"}], "analysisConfiguration": {"emitTrace": "DISABLED"}},
    ),
    (
        "context",
        "traverse_agent_context",
        {
            "agentContextId": "ac-test-context",
            "nodeId": "n1",
            "traversalStrategy": {"direction": "BOTH", "maxDepth": 1},
        },
    ),
]


@pytest.mark.parametrize(("service", "method", "params"), ALLOWED)
def test_allowed_operations_pass_the_guard_and_only_stop_at_signing(
    clients_without_credentials, service, method, params
):
    """With no credentials, an allowed call must fail at SIGNING (NoCredentialsError).

    That proves two things at once: the guard let it through, and nothing was sent to AWS.
    """
    clients = clients_without_credentials
    client = {
        "s3": clients.s3,
        "sts": clients.sts,
        "bedrock-agent": clients.bedrock_agent,
        "bedrock-agent-runtime": clients.bedrock_agent_runtime,
        "context": clients.context,
    }[service]
    with pytest.raises(NoCredentialsError):
        getattr(client, method)(**params)


# ---------------------------------------------------------------------------- #
# Presigned URLs
# ---------------------------------------------------------------------------- #
def test_presigned_get_is_allowed_and_uses_sigv4(clients):
    url = clients.s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": "test-finance-bucket", "Key": "test-prefix/a.pdf"},
        ExpiresIn=300,
    )
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in url
    assert "X-Amz-Expires=300" in url
    assert "X-Amz-Signature=" in url


@pytest.mark.parametrize("method", ["put_object", "delete_object"])
def test_presigned_write_urls_cannot_be_created(clients, method):
    """Also for put_object, which is allowed as a direct call: nobody can be handed a link that writes."""
    with pytest.raises(ReadOnlyViolation):
        clients.s3.generate_presigned_url(
            method, Params={"Bucket": "test-finance-bucket", "Key": "test-prefix/a.pdf"}, ExpiresIn=300
        )


# ---------------------------------------------------------------------------- #
# Document deletion: S3 DeleteObject is allowed for ONE object inside the configured bucket and prefix, and nothing else
# ---------------------------------------------------------------------------- #
GOOD_DELETE = {"Bucket": "test-finance-bucket", "Key": "test-prefix/invoices/INV-001.pdf"}


def test_delete_object_inside_the_configured_scope_passes_the_guard_and_only_stops_at_signing(clients_without_credentials):
    with pytest.raises(NoCredentialsError):  # the guard let it through; nothing was sent
        clients_without_credentials.s3.delete_object(**GOOD_DELETE)


@pytest.mark.parametrize(
    "params",
    [
        {**GOOD_DELETE, "Bucket": "another-bucket"},  # a bucket that is not the configured one
        {**GOOD_DELETE, "Key": "other-prefix/invoices/INV-001.pdf"},  # outside the prefix
        {**GOOD_DELETE, "Key": "test-prefix/"},  # the prefix itself (a folder)
        {**GOOD_DELETE, "Key": "test-prefix/invoices/"},  # a folder
        {**GOOD_DELETE, "Key": "test-prefix/../secret.pdf"},  # path traversal
        {**GOOD_DELETE, "VersionId": "abc"},  # a version, not the current object
        {**GOOD_DELETE, "MFA": "123 456"},
        {"Bucket": "test-finance-bucket"},  # no key
        {"Key": GOOD_DELETE["Key"]},  # no bucket
    ],
)
def test_delete_object_outside_the_configured_scope_is_blocked_before_anything_is_sent(clients, params):
    with pytest.raises(ReadOnlyViolation):
        clients.s3.delete_object(**params)


def test_deleting_many_objects_stays_blocked(clients):
    with pytest.raises(ReadOnlyViolation):
        clients.s3.delete_objects(Bucket="test-finance-bucket", Delete={"Objects": [{"Key": GOOD_DELETE["Key"]}]})


def test_a_presigned_delete_link_can_never_be_made(clients):
    with pytest.raises(ReadOnlyViolation):
        clients.s3.generate_presigned_url("delete_object", Params=GOOD_DELETE, ExpiresIn=60)


def test_a_guard_without_a_scope_refuses_every_delete():
    """A client that was not given the configured bucket and prefix cannot delete anything."""
    from app.aws.read_only_guard import install_read_only_guard

    session = boto3.session.Session(aws_access_key_id="AKIAFAKEFAKEFAKEFAKE", aws_secret_access_key="fake", region_name="us-east-1")
    unscoped = install_read_only_guard(session.client("s3"))
    with pytest.raises(ReadOnlyViolation):
        unscoped.delete_object(**GOOD_DELETE)