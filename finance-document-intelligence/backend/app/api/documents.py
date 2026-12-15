"""Document endpoints.

The document id is validated (and decoded against the configured S3 prefix) before any AWS call is
made. The S3 bucket always comes from configuration, never from the request.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool

from app.dependencies import DocumentServiceDep, IngestionServiceDep, SettingsDep, UploadServiceDep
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
    category: str = Query(min_length=1, max_length=100, description="An existing document folder."),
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
