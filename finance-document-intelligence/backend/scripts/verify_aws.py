"""Verify the AWS setup for Finance Document Intelligence.

Two modes
---------
Default (offline, NO AWS calls)
  1. Installed boto3 / botocore versions.
  2. Required service models exist in the installed SDK.
  3. Application configuration loads from backend/.env (or the environment).
  4. boto3 clients can be created (this only loads local service models).
  5. Operations the application is allowed to call (the read-only allowlist).

``--online`` (live, READ-ONLY)
  Everything above, plus real calls through the application's own guarded clients:
  caller identity, S3 prefix listing, Knowledge Base and data source, ingestion status,
  Agent Context / connection / ontology, one graph search, one traversal and one
  Knowledge Base retrieval. Every client refuses any operation that is not on the
  read-only allowlist, so this script cannot create, change or delete anything.
  Nothing is printed that could be a credential (no keys, tokens or signed URLs).

Usage (from the backend folder, virtual environment active)::

    python scripts\\verify_aws.py
    python scripts\\verify_aws.py --online
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable

# Allow "python scripts/verify_aws.py" to import the "app" package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import boto3  # noqa: E402
import botocore  # noqa: E402
from botocore.exceptions import BotoCoreError, ClientError  # noqa: E402

from app.aws.aws_clients import AwsClients  # noqa: E402
from app.aws.read_only_guard import READ_ONLY_OPERATIONS  # noqa: E402
from app.config import Settings, build_settings  # noqa: E402
from app.utils.exceptions import ConfigurationError, translate_aws_error  # noqa: E402

REQUIRED_SERVICES = ["s3", "bedrock-agent-runtime", "bedrock-agent", "context", "sts"]
_TYPE_PREFIX = re.compile(r"^CUSTOM::[A-Z0-9_]+::")


class Report:
    """Counts failures and prints one aligned line per check."""

    def __init__(self) -> None:
        self.failures = 0
        self.notes: list[str] = []

    def heading(self, text: str) -> None:
        print(f"\n=== {text} ===")

    def ok(self, label: str, detail: str = "") -> None:
        print(f"OK      {label:<34} {detail}".rstrip())

    def info(self, label: str, detail: str = "") -> None:
        print(f"        {label:<34} {detail}".rstrip())

    def fail(self, label: str, detail: str = "") -> None:
        self.failures += 1
        print(f"FAIL    {label:<34} {detail}".rstrip())

    def warn(self, label: str, detail: str = "") -> None:
        print(f"WARN    {label:<34} {detail}".rstrip())


# IAM action(s) each allowlisted operation needs, taken from the official AWS service
# authorization reference (checked in Milestone 2). Used only as a hint when AWS does not
# name the missing action itself.
DOCUMENTED_IAM_ACTIONS: dict[str, str] = {
    "GetCallerIdentity": "(none: always allowed)",
    "ListObjectsV2": "s3:ListBucket",
    "HeadObject": "s3:GetObject",
    "GetObject": "s3:GetObject",
    "GetKnowledgeBase": "bedrock:GetKnowledgeBase",
    "GetDataSource": "bedrock:GetDataSource",
    "ListIngestionJobs": "bedrock:ListIngestionJobs",
    "Retrieve": "bedrock:Retrieve",
    "AgenticRetrieveStream": "bedrock:AgenticRetrieveStream + bedrock:Retrieve",
    "GetDocumentContent": "bedrock:GetDocumentContent",
    "GetAgentContext": "context:GetAgentContext",
    "ListConnections": "context:ListConnections",
    "ListOntologies": "context:ListOntologies",
    "GetOntology": "context:GetOntology",
    "SearchAgentContext": "context:SearchAgentContext",
    "TraverseAgentContext": "context:TraverseAgentContext",
}


def describe_failure(error: BaseException, operation: str) -> str:
    """One-line, credential-free explanation of a failed AWS call (names the missing permission).

    ``operation`` is the AWS operation name. The operation name reported by AWS itself wins
    when present, so the message never shows a check label where an operation belongs.
    """
    translated = translate_aws_error(error, operation)
    real_operation = str(translated.details.get("operation") or operation)
    permission = translated.details.get("missing_permission")
    if translated.code == "aws_access_denied":
        needed = permission or DOCUMENTED_IAM_ACTIONS.get(real_operation)
        return f"access denied for {real_operation}; needs IAM action: {needed or 'unknown'}"
    return f"{translated.code}: {translated.message}"


def attempt(
    report: Report, label: str, call: Callable[[], Any], on_success: Callable[[Any], str], operation: str | None = None
) -> Any:
    """Run one AWS call. ``operation`` is the AWS operation name (defaults to the label)."""
    try:
        result = call()
    except (ClientError, BotoCoreError) as exc:
        report.fail(label, describe_failure(exc, operation or label.split(" ")[0]))
        return None
    report.ok(label, on_success(result))
    return result


def plain(value: Any) -> Any:
    """Unwrap an AWS Context 'AnyValue' union ({"stringValue": "x"}) to a plain value."""
    if isinstance(value, dict) and len(value) == 1:
        return next(iter(value.values()))
    return value


def short_type(node_type: Any) -> str:
    return _TYPE_PREFIX.sub("", str(node_type))


# --------------------------------------------------------------------------- #
# Offline checks
# --------------------------------------------------------------------------- #
def offline_checks(report: Report, settings: Settings, clients: AwsClients) -> None:
    report.heading("SDK versions")
    report.info("python", sys.version.split()[0])
    report.info("boto3", boto3.__version__)
    report.info("botocore", botocore.__version__)

    report.heading("Required service models")
    available = set(boto3.session.Session().get_available_services())
    for name in REQUIRED_SERVICES:
        (report.ok if name in available else report.fail)(name, "" if name in available else "missing from the SDK")

    report.heading("Configuration (from backend/.env or environment)")
    report.info("region", settings.aws_region)
    report.info("s3 bucket / prefix", f"{settings.s3_bucket_name} / {settings.s3_prefix}")
    report.info("knowledge base / data source", f"{settings.bedrock_knowledge_base_id} / {settings.bedrock_data_source_id}")
    report.info("agent context", settings.aws_context_agent_context_id)
    report.info("context connection", settings.aws_context_connection_name)

    report.heading("Client creation (local only, no AWS call)")
    report.info("profile in use", clients.profile_name)
    getters: dict[str, Callable[[], Any]] = {
        "s3": lambda: clients.s3,
        "bedrock-agent-runtime": lambda: clients.bedrock_agent_runtime,
        "bedrock-agent": lambda: clients.bedrock_agent,
        "context": lambda: clients.context,
        "sts": lambda: clients.sts,
    }
    for label, getter in getters.items():
        try:
            report.ok(label, f"endpoint={getter().meta.endpoint_url}")
        except Exception as exc:  # noqa: BLE001 - report every failure
            report.fail(label, f"{type(exc).__name__}: {exc}")

    report.heading("Operations the application may call (read-only allowlist)")
    for service, operations in READ_ONLY_OPERATIONS.items():
        report.info(service, ", ".join(sorted(operations)))


# --------------------------------------------------------------------------- #
# Live, read-only checks
# --------------------------------------------------------------------------- #
def online_checks(report: Report, settings: Settings, clients: AwsClients) -> None:
    report.heading("1. Identity (sts:GetCallerIdentity)")
    identity = attempt(report, "GetCallerIdentity", lambda: clients.sts.get_caller_identity(), lambda r: f"account {r['Account']}")
    if identity is None:
        report.warn("stopping", "no usable AWS credentials; run 'aws login' (or 'aws sso login') and retry")
        return
    report.info("principal", identity["Arn"].split("/")[-2] if "assumed-role" in identity["Arn"] else identity["Arn"])
    if identity["Account"] not in settings.s3_bucket_name:
        report.warn("account vs bucket", "the bucket name does not contain this account id; check you are in the right account")

    s3 = clients.s3
    bucket, prefix = settings.s3_bucket_name, settings.s3_prefix
    report.heading("2. S3 documents")
    pdfs: list[dict[str, Any]] = []

    def list_all() -> tuple[list[dict[str, Any]], str | None]:
        objects: list[dict[str, Any]] = []
        region: str | None = None
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            objects.extend(page.get("Contents", []))
            region = region or page["ResponseMetadata"]["HTTPHeaders"].get("x-amz-bucket-region")
        return objects, region

    listing = attempt(
        report, "ListObjectsV2", list_all,
        lambda r: f"{len(r[0])} objects under the prefix, bucket region {r[1]}",
    )
    if listing is not None:
        objects = listing[0]
        if listing[1] and listing[1] != settings.aws_region:
            report.warn("bucket region", f"bucket is in {listing[1]} but AWS_REGION is {settings.aws_region}; SigV4 preview URLs need the bucket region")
        if objects is not None:
            pdfs = [o for o in objects if o["Key"].lower().endswith(".pdf")]
            folders = Counter(o["Key"][len(prefix):].rsplit("/", 1)[0] for o in pdfs if "/" in o["Key"][len(prefix):])
            report.info("PDF documents", str(len(pdfs)))
            for folder, count in sorted(folders.items()):
                report.info(f"  folder '{folder}'", f"{count} PDFs")
        if pdfs:
            sample = pdfs[0]["Key"]
            attempt(
                report, "HeadObject", lambda: s3.head_object(Bucket=bucket, Key=sample),
                lambda r: f"content-type {r.get('ContentType')}, disposition {r.get('ContentDisposition') or 'none'}",
            )
            attempt(
                report, "GetObject (first 8 bytes)", lambda: s3.get_object(Bucket=bucket, Key=sample, Range="bytes=0-7")["Body"].read(),
                lambda r: f"starts with {r!r}",
            )

    report.heading("3. Bedrock Knowledge Base")
    agent = clients.bedrock_agent
    kb_id, ds_id = settings.bedrock_knowledge_base_id, settings.bedrock_data_source_id
    kb = attempt(
        report, "GetKnowledgeBase", lambda: agent.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"],
        lambda r: f"{r['name']} type={r['knowledgeBaseConfiguration']['type']} status={r['status']}",
    )
    attempt(
        report, "GetDataSource", lambda: agent.get_data_source(knowledgeBaseId=kb_id, dataSourceId=ds_id)["dataSource"],
        lambda r: f"{r['name']} status={r['status']}",
    )
    jobs = attempt(
        report, "ListIngestionJobs",
        lambda: agent.list_ingestion_jobs(
            knowledgeBaseId=kb_id, dataSourceId=ds_id, maxResults=1, sortBy={"attribute": "STARTED_AT", "order": "DESCENDING"}
        )["ingestionJobSummaries"],
        lambda r: (
            f"latest job {r[0]['status']}, scanned {r[0]['statistics'].get('numberOfDocumentsScanned')}, "
            f"failed {r[0]['statistics'].get('numberOfDocumentsFailed')}"
            if r else "no ingestion jobs"
        ),
    )
    if kb is not None:
        kb_type = kb["knowledgeBaseConfiguration"]["type"]
        if kb_type == "MANAGED":
            report.info("retrieval API", "MANAGED knowledge base: use Retrieve / AgenticRetrieveStream (RetrieveAndGenerate is unsupported)")
        else:
            report.warn("knowledge base type", f"{kb_type}: the assistant design assumes MANAGED; re-check the retrieval API")
    if jobs and pdfs and jobs[0]["statistics"].get("numberOfDocumentsScanned") != len(pdfs):
        report.warn("index vs S3", f"last ingestion scanned {jobs[0]['statistics'].get('numberOfDocumentsScanned')} documents, S3 has {len(pdfs)} PDFs")

    runtime = clients.bedrock_agent_runtime
    retrieved = attempt(
        report, "Retrieve (1 query, 3 results)",
        lambda: runtime.retrieve(
            knowledgeBaseId=kb_id, retrievalQuery={"text": "invoice outstanding balance"},
            retrievalConfiguration={"managedSearchConfiguration": {"numberOfResults": 3}},
        )["retrievalResults"],
        lambda r: f"{len(r)} chunks; first from {r[0]['metadata'].get('_document_title') if r else 'n/a'}",
    )
    if retrieved:
        missing = [k for k in ("documentId", "location", "metadata", "score") if k not in retrieved[0]]
        (report.fail if missing else report.ok)("result shape", f"missing {missing}" if missing else "documentId, location, metadata, score present")

    report.heading("4. AWS Context")
    ctx = clients.context
    ac_id = settings.aws_context_agent_context_id
    agent_context = attempt(
        report, "GetAgentContext", lambda: ctx.get_agent_context(agentContextId=ac_id),
        lambda r: f"{r['name']} status={r['status']}",
    )
    connections = attempt(report, "ListConnections", lambda: ctx.list_connections(maxResults=50)["items"], lambda r: f"{len(r)} connection(s)")
    if connections is not None:  # skipped when the list call itself failed, so a denial is not reported as "not found"
        match = [c for c in connections if c["name"] == settings.aws_context_connection_name]
        (report.ok if match else report.fail)(
            f"connection '{settings.aws_context_connection_name}'", f"{match[0]['type']} / {match[0]['status']}" if match else "not found"
        )
    ontologies = attempt(report, "ListOntologies", lambda: ctx.list_ontologies(maxResults=50)["items"], lambda r: f"{len(r)} ontology(ies)")
    if ontologies:
        ont = ontologies[0]
        report.info("ontology", f"{ont['name']} v{ont.get('defaultVersion')} {ont['status']}: {ont.get('nodeTypeCount')} node types, {ont.get('edgeTypeCount')} edge types")
        template = attempt(
            report, "GetOntology", lambda: ctx.get_ontology(ontologyId=ont["id"]).get("template"),
            lambda r: f"template {len(r or '')} characters",
        )
        if template:
            import json

            defs = json.loads(template).get("Ontology", {})
            node_types = [short_type(d.get("typeName")).replace("V::", "") for d in defs.get("NodeTypeDefs", [])]
            report.info("ontology node types", ", ".join(sorted(node_types)))
    if agent_context is not None:
        trace = agent_context.get("traceAnalysisConfig", {}).get("status")
        report.info("trace analysis", f"{trace} (the app does not call Context agentic retrieval, so it stores no traces)")

    report.heading("5. Graph data (search + traverse)")
    search = attempt(
        report, "SearchAgentContext",
        lambda: ctx.search_agent_context(
            agentContextId=ac_id, query="supplier", searchType="AUTO", maxResults=10,
            filter={"equalTo": {"key": "nodeType", "value": {"stringValue": "AWS::BEDROCK_KNOWLEDGE_BASE::DOCUMENT"}}},
        )["items"],
        lambda r: f"{len(r)} document node(s) on page 1",
    )
    if search:
        seed = search[0]["nodeId"]
        attempt(
            report, "TraverseAgentContext (depth 1)",
            lambda: ctx.traverse_agent_context(
                agentContextId=ac_id, nodeId=seed, traversalStrategy={"direction": "BOTH", "maxDepth": 1}, maxResults=50
            )["items"],
            lambda r: f"{len(r)} neighbor(s); edge types {sorted({short_type(plain(e['properties'].get('edgeType'))) for n in r for e in n.get('pathEdges', [])})}",
        )
    report.info("note", "graph content is not counted here; the backend graph endpoint reports the full census")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--online", action="store_true", help="also run live, read-only checks against AWS")
    args = parser.parse_args()

    report = Report()
    try:
        settings = build_settings()
    except ConfigurationError as exc:
        print(f"FAIL    configuration: {exc}")
        return 1
    clients = AwsClients(settings)

    offline_checks(report, settings, clients)
    if args.online:
        online_checks(report, settings, clients)

    print()
    if report.failures:
        print(f"RESULT: {report.failures} problem(s) found.")
        return 1
    print("RESULT: " + ("online verification passed (read-only)." if args.online else "offline verification passed. (No AWS calls were made.)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
