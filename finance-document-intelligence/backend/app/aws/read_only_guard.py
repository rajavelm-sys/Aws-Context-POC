"""SDK-level read-only guard (with a short, explicit list of approved writes).

The project rule is that no existing AWS resource is ever changed or deleted, and that the only things the
application writes are the ones listed in ``APPROVED_WRITE_OPERATIONS``: new documents uploaded to the
configured S3 prefix, the start of a Knowledge Base ingestion job, and (only when the operator switches document deletion on)
the deletion of ONE existing document object under that prefix. The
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

import re
from dataclasses import dataclass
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
            # Curation: the change sets held for review and the policies that hold them (read only).
            "GetChangeSet",
            "ListCurationPolicies",
            "GetCurationPolicy",
            "ListCurationProposals",
            "GetCurationProposal",
            # How data got into the graph: the change sets of the agent context and what each one wrote
            # (DATA_SOURCE_EXTRACTION, ENTITY_RESOLUTION...). Read-only; used to tell whether a newly indexed
            # document has been processed by AWS Context.
            "ListChangeSets",
            "ListChangeSetOperations",
            # Agentic retrieval over the Agent Context, for the side-by-side comparison. It reads only, but the
            # service stores the call's trace unless analysisConfiguration.emitTrace is DISABLED, so the guard below
            # refuses the call without that setting. The non-streaming AgenticRetrieve stays blocked.
            "AgenticRetrieveStream",
        }
    ),
}

# Operations that are only allowed with a specific request value: (service, operation) -> (parameter path, value).
REQUIRED_PARAMETERS: Mapping[tuple[str, str], tuple[tuple[str, ...], str]] = {
    ("context", "AgenticRetrieveStream"): (("analysisConfiguration", "emitTrace"), "DISABLED"),
}


# The only writes the application may make. Each entry is a deliberate, reviewed decision; ``tests/test_read_only_guard.py``
# pins the exact set, and docs/03_AWS_Configuration.md lists the IAM action each one needs.
APPROVED_WRITE_OPERATIONS: Mapping[str, frozenset[str]] = {
    # Upload a new document under the configured prefix (s3:PutObject). The upload is written with a
    # conditional header, so an existing object can never be overwritten.
    "s3": frozenset({"PutObject", "DeleteObject"}),
    # DeleteObject removes ONE object. It is refused by the guard unless the request names the configured bucket, a key inside the
    # configured prefix that is not a folder marker, and no version id (see `S3WriteScope`). DeleteObjects is not on the list.
    # Start an ingestion job for the existing data source, so the uploaded document is indexed. It changes no
    # configuration: it only asks the Knowledge Base to read the prefix again. IAM needs bedrock:StartIngestionJob
    # on the knowledge base and bedrock:AssociateThirdPartyKnowledgeBase (permission-only, no resource type).
    "bedrock-agent": frozenset({"StartIngestionJob"}),
    # Removal of document-derived entities from the AWS Context graph. Only usable while the operator has switched
    # CONTEXT_GRAPH_DELETION_ENABLED on, and then only inside `ContextWriteScope`: a change set that consists of nothing but
    # `delete` operations on named business nodes, and the decision on that change set's curation proposal.
    "context": frozenset({"CreateChangeSet", "AcceptCurationProposal", "RejectCurationProposal"}),
}

# Node ids the cleanup may name: `<lowerCamelType>:<16 hex digits>`, the shape of the entities the data-source extraction writes
# (supplier:3ecd33af1f94bafb). Ontology schema nodes, the retrieval instruction, the API node, datatype nodes, canonical (entity
# resolution) nodes and Document nodes do not have this shape, so the guard refuses them whatever the caller says.
BUSINESS_NODE_ID = re.compile(r"^[a-z][A-Za-z]{2,40}:[0-9a-f]{16}$")
NOT_BUSINESS_PREFIXES = ("canonical:", "document:", "ontology-schema:", "https:")


@dataclass(frozen=True)
class S3WriteScope:
    """The only place an S3 write may go: this bucket, keys under this prefix."""

    bucket: str
    prefix: str

    def allows_delete(self, params: Any) -> bool:
        if not isinstance(params, dict) or set(params) - {"Bucket", "Key"}:  # no VersionId, no MFA, no other option
            return False
        key = params.get("Key")
        return (
            bool(self.bucket)
            and bool(self.prefix)
            and params.get("Bucket") == self.bucket
            and isinstance(key, str)
            and key.startswith(self.prefix)
            and not key.endswith("/")
            and ".." not in key.split("/")
        )


@dataclass(frozen=True)
class ContextWriteScope:
    """The only graph write that may go out: delete operations on business nodes of this agent context."""

    agent_context_id: str
    max_operations: int = 100

    def allows(self, operation: str, params: Any) -> bool:
        if not isinstance(params, dict) or not self.agent_context_id or params.get("agentContextId") != self.agent_context_id:
            return False
        if operation in ("AcceptCurationProposal", "RejectCurationProposal"):
            return set(params) <= {"agentContextId", "curationProposalId", "revisionId", "clientToken"} and bool(params.get("curationProposalId"))
        if operation != "CreateChangeSet" or set(params) - {"agentContextId", "operations", "clientToken"}:  # no accessControlConfig
            return False
        operations = params.get("operations")
        if not isinstance(operations, list) or not 1 <= len(operations) <= self.max_operations:
            return False
        seen: set[str] = set()
        for item in operations:
            if not isinstance(item, dict) or set(item) != {"delete"} or not isinstance(item["delete"], dict) or set(item["delete"]) != {"entity"}:
                return False
            entity = item["delete"]["entity"]
            if not isinstance(entity, dict) or set(entity) != {"nodeId"}:
                return False
            node_id = entity["nodeId"]
            if not isinstance(node_id, str) or node_id in seen or node_id.startswith(NOT_BUSINESS_PREFIXES) or not BUSINESS_NODE_ID.match(node_id):
                return False
            seen.add(node_id)
        return True


class ReadOnlyViolation(RuntimeError):
    """Raised when code tries to call an AWS operation that is not on the read-only allowlist."""


def install_read_only_guard(client: Any, *, s3_scope: S3WriteScope | None = None, context_scope: ContextWriteScope | None = None) -> Any:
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
        if service == "s3" and operation == "DeleteObject" and not (s3_scope and s3_scope.allows_delete(params)):
            raise ReadOnlyViolation(
                f"Blocked AWS operation s3.DeleteObject: a delete must name the configured bucket and one object (not a folder) "
                f"under the configured prefix, with no other option."
            )
        if service == "context" and operation in writes and not (context_scope and context_scope.allows(operation, params)):
            raise ReadOnlyViolation(
                f"Blocked AWS operation context.{operation}: graph changes are off (CONTEXT_GRAPH_DELETION_ENABLED), or the request "
                "is not a change set of delete operations on named business nodes of the configured agent context."
            )
        required = REQUIRED_PARAMETERS.get((service, operation))
        if required:
            path, expected = required
            value: Any = params
            for part in path:
                value = value.get(part) if isinstance(value, dict) else None
            if value != expected:
                raise ReadOnlyViolation(
                    f"Blocked AWS operation {service}.{operation}: the request must set {'.'.join(path)}={expected} "
                    "so that AWS stores nothing about the call."
                )

    # Fires for every operation of this client, before the request is built or signed.
    client.meta.events.register("before-parameter-build", _check)
    return client
