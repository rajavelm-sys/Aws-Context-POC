"""Export the graph cleanup dry run to docs/reports (read only: nothing is written to AWS).

    cd backend
    .\\.venv\\Scripts\\python.exe scripts\\export_cleanup_plan.py

Reads the AWS Context change-set history, the S3 listing, the Knowledge Base jobs and the curation policies, builds the plan the
Documents page shows, and writes two files that can be reviewed and kept with the project:

    docs/reports/graph-cleanup-dry-run.json   the complete machine-readable plan
    docs/reports/graph-cleanup-dry-run.md     the same, for a person: every entity id, name, type, source document and reason

The script refuses to run when graph deletion is switched on, so it can never be mistaken for the real operation.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.aws.aws_clients import AwsClients  # noqa: E402
from app.aws.context_service import ContextService  # noqa: E402
from app.aws.knowledge_base_ingestion import KnowledgeBaseIngestion  # noqa: E402
from app.aws.s3_service import S3Service  # noqa: E402
from app.config import build_settings  # noqa: E402
from app.schemas.cleanup import CleanupPlan  # noqa: E402
from app.services.deletion_store import DeletionStore  # noqa: E402
from app.services.graph_cleanup import GraphCleanupService  # noqa: E402

REPORTS = BACKEND.parent / "docs" / "reports"


def short_type(node_type: str | None) -> str:
    return (node_type or "").split("::")[-1].replace("_", " ").title() or "Unknown"


def markdown(plan: CleanupPlan, generated: str) -> str:
    hold = plan.review_hold
    lines = [
        "# Graph cleanup: dry-run report",
        "",
        f"Generated {generated} (UTC). **Read only: nothing was written to AWS.** Machine-readable copy: `docs/reports/graph-cleanup-dry-run.json`.",
        "",
        "| | |",
        "|---|---|",
        f"| Plan hash | `{plan.plan_hash}` |",
        f"| Agent context | `{plan.agent_context_id}` |",
        f"| Scope | {plan.scope} |",
        f"| Change sets read | {plan.change_sets_read} |",
        f"| Entities to delete | **{len(plan.to_delete)}** |",
        f"| Entities kept | {len(plan.to_retain)} |",
        f"| Blockers | {'; '.join(plan.blockers) or 'none'} |",
        f"| Graph deletion enabled | {plan.graph_deletion_enabled} |",
        f"| Executable now | {plan.executable} |",
        "",
        "## Is a change set held for review? (read from the policy documents)",
        "",
        f"**{'Yes' if hold and hold.held else 'No'}.** {hold.reason if hold else 'The policies could not be read.'}",
        "",
    ]
    for policy in hold.policies if hold else []:
        lines.append(f"- `{policy.id}` ({policy.name}, version {policy.version}): holds DIRECT_MODIFICATION = **{policy.holds}**. {policy.why}.")
    lines += [
        "",
        "Until an associated, ACTIVE policy holds `DIRECT_MODIFICATION`, `CreateChangeSet` would apply at once and could not be inspected, so the application refuses to create one.",
        "",
        "## Preserved (never touched)",
        "",
        f"{plan.preserved.ontology_classes} ontology classes, {plan.preserved.ontology_properties} ontology properties, {plan.preserved.retrieval_instructions} retrieval instruction, {plan.preserved.other_system_nodes} other system node(s). Datatype nodes and canonical nodes are never candidates either.",
        "",
        f"## Entities that would be deleted ({len(plan.to_delete)})",
        "",
        "Each one was written only by the data-source extraction, belongs to documents that are all gone from S3, and has no relationship to a kept entity.",
        "",
        "| # | Entity id | Name | Type | Source document | Source document id (Document node) | Reason |",
        "|---|-----------|------|------|-----------------|------------------------------------|--------|",
    ]
    for number, item in enumerate(plan.to_delete, start=1):
        names = "<br>".join(f"{d.name} ({d.state})" for d in item.source_documents) or "none"
        ids = "<br>".join(f"`{d.node_id}`" for d in item.source_documents) or "none"
        lines.append(f"| {number} | `{item.node_id}` | {item.label} | {short_type(item.node_type)} | {names} | {ids} | {item.reason_code.value}: {item.reason} |")
    lines += ["", f"## Entities that are kept ({len(plan.to_retain)})", "", "| Entity id | Name | Type | Reason |", "|-----------|------|------|--------|"]
    for item in plan.to_retain:
        lines.append(f"| `{item.node_id}` | {item.label} | {short_type(item.node_type)} | {item.reason_code.value}: {item.reason} |")
    lines += ["", f"## Documents the history knows ({len(plan.documents)})", "", "| Document | S3 key | State | Document node still in the graph |", "|----------|--------|-------|-----------------------------------|"]
    for document in plan.documents:
        lines.append(f"| {document.name} | `{document.key}` | {document.state} | {document.node_in_graph} |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    settings = build_settings()
    if settings.context_graph_deletion_enabled:
        print("CONTEXT_GRAPH_DELETION_ENABLED is on: this export is for the disabled, read-only state. Nothing was done.")
        return 2
    clients = AwsClients(settings)
    with TemporaryDirectory() as scratch:  # the service wants a store; the dry run is not kept
        service = GraphCleanupService(
            clients=clients,
            context=ContextService(clients, settings),
            s3=S3Service(clients, settings),
            knowledge_base=KnowledgeBaseIngestion(clients, settings),
            store=DeletionStore(Path(scratch) / "scratch.db"),
            settings=settings,
        )
        plan, _ledger = service.compute()
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "graph-cleanup-dry-run.json").write_text(json.dumps(plan.model_dump(mode="json", exclude={"history"}), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (REPORTS / "graph-cleanup-dry-run.md").write_text(markdown(plan, generated), encoding="utf-8")
    print(f"{len(plan.to_delete)} to delete, {len(plan.to_retain)} kept, hold={plan.review_hold.held if plan.review_hold else None}, plan {plan.plan_hash[:16]}")
    print(f"Written to {REPORTS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
