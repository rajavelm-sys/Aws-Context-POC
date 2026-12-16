"""Document endpoints.

The document id is validated (and decoded against the configured S3 prefix) before any AWS call is
made. The S3 bucket always comes from configuration, never from the request.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool

from app.dependencies import (
    CleanupServiceDep,
    DeletionServiceDep,
    DocumentServiceDep,
    IngestionServiceDep,
    ReconciliationServiceDep,
    SettingsDep,
    UploadServiceDep,
)
from app.schemas.cleanup import PLAN_ID_PATTERN, ApprovePlanRequest, CleanupPlan, ReconciliationReport, ReconciliationRun, ReviewHold
from app.schemas.deletion import OPERATION_ID_PATTERN, DeletionOperation, DeletionOptions, StartDeletionRequest
from app.schemas.document import DocumentList, DocumentMetadata, PreviewUrl
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.upload import IngestionStatusResponse, ProcessingStatus, UploadOptions, UploadResponse
from app.utils.exceptions import PayloadTooLarge, UnsupportedMediaType, ValidationFailed
from app.utils.rate_limit import limit_ingest, limit_upload

router = APIRouter(prefix="/documents", tags=["Documents"])


@router.get(
    "",
    response_model=DocumentList,
    summary="List PDF documents in the configured S3 prefix",
    responses=ERROR_RESPONSES,
)
def list_documents(service: DocumentServiceDep) -> DocumentList:
    return service.list_documents()


# The two upload routes come before "/{document_id}" so that "upload" is never read as a document id.
@router.get(
    "/upload/options",
    response_model=UploadOptions,
    summary="Folders, file types and size limit for an upload",
    responses=ERROR_RESPONSES,
)
def upload_options(service: UploadServiceDep) -> UploadOptions:
    return service.options()


@router.post(
    "/upload",
    response_model=UploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a new PDF document to an existing folder of the configured S3 prefix",
    description=(
        "The request body is the PDF itself (`Content-Type: application/pdf`); the folder and the file name are "
        "query parameters. Nothing is overwritten and a file whose content is already stored is refused. The "
        "response is only sent after S3 has confirmed the object, and its status is `UPLOADED`."
    ),
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_upload)],
)
async def upload_document(
    request: Request,
    service: UploadServiceDep,
    settings: SettingsDep,
    category: str = Query(min_length=1, max_length=100, description="A category id from GET /documents/upload/options (the S3 folder), for example 'invoices'."),
    filename: str = Query(min_length=1, max_length=255, description="The file name, ending in .pdf."),
) -> UploadResponse:
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type not in ("application/pdf", "application/octet-stream"):
        raise UnsupportedMediaType("Send the file as application/pdf.")
    limit = settings.upload_max_bytes
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise PayloadTooLarge(f"The file is larger than the {limit // (1024 * 1024)} MB limit.", details={"max_bytes": limit})
    # At most settings.upload_max_concurrent uploads are received at once; a further one is refused at once (429 upload_busy).
    with request.app.state.limits.upload_slot():
        chunks: list[bytes] = []
        received = 0
        async for chunk in request.stream():  # stop reading as soon as the limit is passed
            received += len(chunk)
            if received > limit:
                raise PayloadTooLarge(f"The file is larger than the {limit // (1024 * 1024)} MB limit.", details={"max_bytes": limit})
            chunks.append(chunk)
        if received == 0:
            raise ValidationFailed("The request has no file content.")
        # The AWS calls block, so they run in the thread pool, not on the event loop.
        return await run_in_threadpool(service.upload, category=category, filename=filename, data=b"".join(chunks))


# Deletion routes also come before "/{document_id}". Nothing is deleted unless DOCUMENT_DELETION_ENABLED=true.
@router.get(
    "/deletion-options",
    response_model=DeletionOptions,
    summary="Whether document deletion is switched on, and where it would delete",
    responses=ERROR_RESPONSES,
)
def deletion_options(service: DeletionServiceDep) -> DeletionOptions:
    return service.options()


@router.get(
    "/deletions/{operation_id}",
    response_model=DeletionOperation,
    summary="Status of one deletion: S3, Knowledge Base and AWS Context steps, errors and audit trail",
    responses=ERROR_RESPONSES,
)
def get_deletion(operation_id: Annotated[str, Path(pattern=OPERATION_ID_PATTERN.pattern, max_length=64)], response: Response, service: DeletionServiceDep) -> DeletionOperation:
    response.headers["Cache-Control"] = "no-store"
    return service.get(operation_id)


@router.post(
    "/deletions/{operation_id}/retry",
    response_model=DeletionOperation,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Retry the failed Knowledge Base or AWS Context step of a deletion",
    description="Only a deletion whose S3 step is recorded as deleted can be retried, and S3 is never touched again.",
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_ingest)],
)
def retry_deletion(operation_id: Annotated[str, Path(pattern=OPERATION_ID_PATTERN.pattern, max_length=64)], service: DeletionServiceDep) -> DeletionOperation:
    return service.retry(operation_id)


# ---- AWS Context graph cleanup and reconciliation. Also before "/{document_id}". The dry run and the scan only read. ----
PlanId = Annotated[str, Path(pattern=PLAN_ID_PATTERN.pattern, max_length=64)]


@router.get(
    "/cleanup/readiness",
    response_model=ReviewHold,
    summary="Whether a curation policy holds direct changes for review, read from the policy documents (reads only)",
    description=(
        "Reads the policies associated with the agent context and their published documents. A graph cleanup change set is only created "
        "when this says `held: true`: otherwise AWS Context would apply it at once."
    ),
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_ingest)],
)
def cleanup_readiness(response: Response, service: CleanupServiceDep) -> ReviewHold:
    response.headers["Cache-Control"] = "no-store"
    return service.readiness()


@router.post(
    "/cleanup/plans",
    response_model=CleanupPlan,
    status_code=status.HTTP_201_CREATED,
    summary="Dry run: which graph entities would be deleted and which kept (reads only)",
    description=(
        "Replays the AWS Context change-set history, cross-checks every candidate with a live traversal and answers with the "
        "entities that only deleted documents referenced (`to_delete`) and everything else with the reason it is kept (`to_retain`). "
        "Nothing is written to AWS. The plan hash is what an approval must name."
    ),
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_ingest)],
)
def create_cleanup_plan(service: CleanupServiceDep) -> CleanupPlan:
    return service.dry_run()


@router.get("/cleanup/plans/latest", response_model=CleanupPlan | None, summary="The newest cleanup plan, or null", responses=ERROR_RESPONSES)
def latest_cleanup_plan(response: Response, service: CleanupServiceDep) -> CleanupPlan | None:
    response.headers["Cache-Control"] = "no-store"
    return service.latest()


@router.get("/cleanup/plans/{plan_id}", response_model=CleanupPlan, summary="One cleanup plan with its audit trail", responses=ERROR_RESPONSES)
def get_cleanup_plan(plan_id: PlanId, response: Response, service: CleanupServiceDep) -> CleanupPlan:
    response.headers["Cache-Control"] = "no-store"
    return service.get(plan_id)


@router.post(
    "/cleanup/plans/{plan_id}/draft",
    response_model=CleanupPlan,
    summary="Back up the nodes and create the change set that is held for review (needs CONTEXT_GRAPH_DELETION_ENABLED)",
    description=(
        "Checks that the plan is still exact, writes the backup file, creates ONE change set of delete operations and compares every "
        "operation with the plan. The change set stays held for review: nothing is applied by this call. `403 graph_deletion_disabled` "
        "while graph deletion is off."
    ),
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_ingest)],
)
def draft_cleanup(plan_id: PlanId, body: ApprovePlanRequest, service: CleanupServiceDep) -> CleanupPlan:
    return service.create_draft(plan_id, body.plan_hash)


@router.post(
    "/cleanup/plans/{plan_id}/publish",
    response_model=CleanupPlan,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Approve the held change set: AWS Context applies it, then the graph is verified",
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_ingest)],
)
def publish_cleanup(plan_id: PlanId, body: ApprovePlanRequest, service: CleanupServiceDep) -> CleanupPlan:
    return service.publish(plan_id, body.plan_hash)


@router.post("/cleanup/plans/{plan_id}/reject", response_model=CleanupPlan, summary="Discard a dry run, or reject the held change set", responses=ERROR_RESPONSES, dependencies=[Depends(limit_ingest)])
def reject_cleanup(plan_id: PlanId, service: CleanupServiceDep) -> CleanupPlan:
    return service.reject(plan_id)


@router.post("/cleanup/plans/{plan_id}/verify", response_model=CleanupPlan, summary="Read the graph again and check an applied plan (reads only)", responses=ERROR_RESPONSES, dependencies=[Depends(limit_ingest)])
def verify_cleanup(plan_id: PlanId, service: CleanupServiceDep) -> CleanupPlan:
    return service.verify(plan_id)


@router.get(
    "/reconciliation",
    response_model=ReconciliationReport,
    summary="Documents deleted outside the application that the Knowledge Base or the graph still holds (reads only)",
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_ingest)],
)
def reconciliation_report(response: Response, service: ReconciliationServiceDep) -> ReconciliationReport:
    response.headers["Cache-Control"] = "no-store"
    return service.scan()


@router.post(
    "/reconciliation/run",
    response_model=ReconciliationRun,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Run the Knowledge Base and Context steps for documents deleted outside the application",
    description="Never deletes in S3. `403 deletion_disabled` unless DOCUMENT_DELETION_ENABLED=true. Safe to call repeatedly or from a scheduler or an S3 event target.",
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_ingest)],
)
def run_reconciliation(service: ReconciliationServiceDep) -> ReconciliationRun:
    return service.run()


@router.post(
    "/{document_id}/deletions",
    response_model=DeletionOperation,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Permanently delete one document (S3, then Knowledge Base, then an AWS Context check)",
    description=(
        "The body only carries the file name the reader typed; the bucket and key come from the document id and the configuration. "
        "The answer is the queued operation: follow it with `GET /api/documents/deletions/{operation_id}`. "
        "`403 deletion_disabled` unless the operator has set DOCUMENT_DELETION_ENABLED=true."
    ),
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_ingest)],
)
def start_deletion(document_id: str, body: StartDeletionRequest, service: DeletionServiceDep) -> DeletionOperation:
    return service.start(document_id, body.confirm_name)

@router.get(
    "/{document_id}",
    response_model=DocumentMetadata,
    summary="Document metadata",
    responses=ERROR_RESPONSES,
)
def get_document(document_id: str, service: DocumentServiceDep) -> DocumentMetadata:
    return service.get_document(document_id)


@router.get(
    "/{document_id}/preview",
    response_model=PreviewUrl,
    summary="Short-lived presigned URL (SigV4) for an inline PDF preview",
    responses=ERROR_RESPONSES,
)
def get_document_preview(document_id: str, response: Response, service: DocumentServiceDep) -> PreviewUrl:
    # The URL is a bearer credential for one document: never let a browser or proxy store it.
    response.headers["Cache-Control"] = "no-store"
    return service.preview(document_id)


@router.post(
    "/{document_id}/ingest",
    response_model=IngestionStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start Knowledge Base ingestion of an uploaded document",
    description=(
        "Starts an ingestion job for the existing data source, unless the document is already indexed (nothing is "
        "started, status 200) or a job that includes it is already running (that job is followed, no second job is "
        "started). The answer is `INGESTION_IN_PROGRESS` with the job id; the document is only `INGESTION_COMPLETED` "
        "when the Knowledge Base lists it as INDEXED, which `GET .../ingestion-status` reports. `409` means another "
        "job that started before this upload is running: try again when it has finished."
    ),
    responses=ERROR_RESPONSES,
    dependencies=[Depends(limit_ingest)],
)
def start_ingestion(document_id: str, response: Response, service: IngestionServiceDep) -> IngestionStatusResponse:
    result = service.ingest(document_id)
    if result.status is ProcessingStatus.INGESTION_COMPLETED:
        response.status_code = status.HTTP_200_OK  # nothing was started: it is already indexed
    return result


@router.get(
    "/{document_id}/ingestion-status",
    response_model=IngestionStatusResponse,
    summary="Ingestion status of one document, from what AWS reports now",
    description=(
        "Reads only. `INGESTION_COMPLETED` only when the Knowledge Base lists this document as INDEXED. "
        "`poll_after_seconds` says when to ask again and is null once the status is final. Pass `ingestion_job_id` "
        "(returned by the POST) to follow one specific job."
    ),
    responses=ERROR_RESPONSES,
)
def get_ingestion_status(
    document_id: str,
    service: IngestionServiceDep,
    ingestion_job_id: str | None = Query(default=None, max_length=32, description="The job to follow; by default the newest job that can include the document."),
) -> IngestionStatusResponse:
    return service.status(document_id, ingestion_job_id)
