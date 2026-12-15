"""SDK-level read-only guard (with a short, explicit list of approved writes).

The project rule is that no existing AWS resource is ever changed or deleted, and that the only things the
application writes are the ones listed in ``APPROVED_WRITE_OPERATIONS``: new documents uploaded to the
configured S3 prefix, and the start of a Knowledge Base ingestion job. The
identity running the app may be far more powerful than that (for example an
administrator role), so the rule is enforced here, inside the SDK, and not left to IAM.

Every client created by ``AwsClients`` is wrapped by ``install_read_only_guard``. A call
to any operation that is in neither ``READ_ONLY_OPERATIONS`` nor ``APPROVED_WRITE_OPERATIONS`` raises
``ReadOnlyViolation`` BEFORE the request is built, signed or sent, so nothing reaches AWS. An approved write is
refused when it is only being presigned: no one can be handed a link that writes to the bucket.

This list is also the exact inventory of AWS operations the application uses. It is kept
as small as possible: adding an operation is a deliberate, reviewable decision, and
``tests/test_read_only_guard.py`` pins the exact set. Every operation here was checked
against the official AWS service authorization reference and none authorizes a
write-level IAM action.
"""

from __future__ import annotations

from typing import Any, Mapping

# service name (as used by boto3) -> operations the application may call.
READ_ONLY_OPERATIONS: Mapping[str, frozenset[str]] = {
    # Identity check. Needs no IAM permission.
    "sts": frozenset({"GetCallerIdentity"}),
    # Documents: list the prefix, read metadata, and presign the PDF preview (a presigned
    # GET is authorized as GetObject). HeadBucket is not used: it needs a prefix-less
    # s3:ListBucket, which a prefix-scoped policy would not grant.
    "s3": frozenset({"ListObjectsV2", "HeadObject", "GetObject"}),
    # Knowledge Base control plane, reads only:
    #   GetKnowledgeBase / GetDataSource - configuration
    #   ListIngestionJobs / GetIngestionJob - ingestion job status
    #   ListKnowledgeBaseDocuments - the indexing status of each document (identified by its S3 URI)
    "bedrock-agent": frozenset({"GetKnowledgeBase", "GetDataSource", "ListIngestionJobs", "GetIngestionJob", "ListKnowledgeBaseDocuments"}),
    # Knowledge Base runtime for a MANAGED knowledge base:
    #   Retrieve              - passages for a query
    #   AgenticRetrieveStream - planned retrieval plus a generated answer with citations
    #   GetDocumentContent    - the parsed text of one whole document (used for invoice fields)
    # RetrieveAndGenerate is deliberately NOT here: the IAM reference classifies it as
    # write-level, and the SDK documents that it cannot be used with managed knowledge bases.
    "bedrock-agent-runtime": frozenset({"Retrieve", "AgenticRetrieveStream", "GetDocumentContent"}),
    # AWS Context: read the Agent Context, its connection list and ontology, then search and
    # traverse the graph. context:AgenticRetrieve* is deliberately NOT here: the assistant
    # uses the Bedrock Knowledge Base API, and those calls would store a trace unless
    # emitTrace is explicitly DISABLED.
    "context": frozenset(
        {
            "GetAgentContext",
            "ListConnections",
            "ListOntologies",
            "GetOntology",
            "SearchAgentContext",
            "TraverseAgentContext",
            # How data got into the graph: the change sets of the agent context and what each one wrote
            # (DATA_SOURCE_EXTRACTION, ENTITY_RESOLUTION...). Read-only; used to tell whether a newly indexed
            # document has been processed by AWS Context.
            "ListChangeSets",
            "ListChangeSetOperations",
        }
    ),
}


# The only writes the application may make. Each entry is a deliberate, reviewed decision; ``tests/test_read_only_guard.py``
# pins the exact set, and docs/03_AWS_Configuration.md lists the IAM action each one needs.
APPROVED_WRITE_OPERATIONS: Mapping[str, frozenset[str]] = {
    # Upload a new document under the configured prefix (s3:PutObject). The upload is written with a
    # conditional header, so an existing object can never be overwritten.
    "s3": frozenset({"PutObject"}),
    # Start an ingestion job for the existing data source, so the uploaded document is indexed. It changes no
    # configuration: it only asks the Knowledge Base to read the prefix again. IAM needs bedrock:StartIngestionJob
    # on the knowledge base and bedrock:AssociateThirdPartyKnowledgeBase (permission-only, no resource type).
    "bedrock-agent": frozenset({"StartIngestionJob"}),
}


class ReadOnlyViolation(RuntimeError):
    """Raised when code tries to call an AWS operation that is not on the read-only allowlist."""


def install_read_only_guard(client: Any) -> Any:
    """Make ``client`` reject every operation that is not on the allowlist. Returns the client."""
    service = client.meta.service_model.service_name
    reads = READ_ONLY_OPERATIONS.get(service, frozenset())
    writes = APPROVED_WRITE_OPERATIONS.get(service, frozenset())
    allowed = reads | writes

    def _check(params: Any = None, model: Any = None, context: Any = None, **_: Any) -> None:
        operation = getattr(model, "name", None)
        if operation in writes and (context or {}).get("is_presign_request"):
            raise ReadOnlyViolation(
                f"Blocked AWS operation {service}.{operation}: a presigned URL that writes is not allowed."
            )
        if operation not in allowed:
            raise ReadOnlyViolation(
                f"Blocked AWS operation {service}.{operation}: this application is read-only "
                f"and only {sorted(allowed) or 'no operations'} are allowed for '{service}'."
            )

    # Fires for every operation of this client, before the request is built or signed.
    client.meta.events.register("before-parameter-build", _check)
    return client
