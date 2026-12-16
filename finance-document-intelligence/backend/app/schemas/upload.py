"""Upload models and the processing statuses of an uploaded document."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field

from app.schemas.document import DocumentMetadata


class ProcessingStatus(str, Enum):
    """Where an uploaded document is on its way from the browser to the Knowledge Graph.

    A status is only reported after AWS has confirmed the step it names. The later statuses are set by later
    parts of the workflow; the upload endpoint itself only ever reports ``UPLOADED``.
    """

    UPLOADED = "UPLOADED"  # S3 has the object (confirmed by a HeadObject after the upload)
    INGESTION_IN_PROGRESS = "INGESTION_IN_PROGRESS"
    INGESTION_COMPLETED = "INGESTION_COMPLETED"  # the Knowledge Base reports the document INDEXED
    CONTEXT_PROCESSING = "CONTEXT_PROCESSING"  # indexed, but its Document node is not in AWS Context yet
    CONTEXT_EXTRACTING = "CONTEXT_EXTRACTING"  # the Document node is in AWS Context; its entities and relationships are not there yet
    GRAPH_UPDATED = "GRAPH_UPDATED"  # the Document node is in AWS Context and its extraction has been checked
    FAILED = "FAILED"


class ContextStatus(str, Enum):
    """Where the document is in AWS Context, once the Knowledge Base has indexed it."""

    PROCESSING = "PROCESSING"  # waiting for the Document node
    EXTRACTING = "EXTRACTING"  # the Document node is there; waiting for the entities and relationships extracted from it
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class CategoryOption(BaseModel):
    """One choice of the Category dropdown."""

    id: str = Field(description="The S3 folder under the configured prefix. This is the value the upload request carries as `category`.")
    label: str = Field(description="The name shown to the person, for example 'Supplier Contract'.")
    has_documents: bool = Field(description="Whether the folder holds at least one PDF now. A category without documents can still be chosen.")
    predefined: bool = Field(description="True for the finance catalogue; false for another folder that already holds documents.")


class UploadOptions(BaseModel):
    """What the upload form needs to know, read from the live S3 listing and the configuration."""

    categories: list[str] = Field(description="The `id` of every category in `category_options`: the folders a file can be uploaded to.")
    category_options: list[CategoryOption] = Field(default_factory=list, description="The choices of the Category dropdown, in display order.")
    accepted_extensions: list[str] = Field(description="Accepted file extensions, with the dot.")
    accepted_content_types: list[str]
    max_bytes: int = Field(description="Largest accepted file, in bytes.")


class UploadResponse(BaseModel):
    document: DocumentMetadata
    status: ProcessingStatus
    sha256: str = Field(description="SHA-256 of the uploaded bytes (hex). S3 verified it on receipt.")
    message: str


class IngestionStatusResponse(BaseModel):
    """Where one document is in the Knowledge Base ingestion, worked out from what AWS reports right now.

    ``INGESTION_COMPLETED`` means the Knowledge Base lists this very document as INDEXED. A job that was started,
    or even a job that completed, is not enough.
    """

    document: DocumentMetadata
    status: ProcessingStatus
    ingestion_job_id: str | None = Field(default=None, description="The job this status follows, when there is one.")
    ingestion_job_status: str | None = Field(default=None, description="The job status as AWS reports it (STARTING, IN_PROGRESS, COMPLETE, FAILED, STOPPING, STOPPED).")
    knowledge_base_document_status: str | None = Field(default=None, description="The document status in the Knowledge Base (for example INDEXED, PENDING, FAILED), or null when it is not listed.")
    started_by_this_request: bool = Field(default=False, description="True when this request started a new ingestion job.")
    attached_to_running_job: bool = Field(default=False, description="True when a job that was already running is followed instead of starting another.")
    reason: str | None = Field(default=None, description="Machine-readable cause for FAILED, or a note such as 'waiting_for_index'.")
    message: str
    failure_reasons: list[str] = Field(default_factory=list, description="Reasons AWS gave for a failure (at most 5, shortened).")
    statistics: dict[str, int] | None = Field(default=None, description="Document counts of the job, as AWS reports them.")
    started_at: datetime | None = None
    updated_at: datetime | None = None
    poll_after_seconds: int | None = Field(default=None, description="When to ask again. Null when the status is final.")
    document_id: str | None = Field(default=None, description="The id of the document this status is about.")
    ingestion_status: ProcessingStatus | None = Field(default=None, description="The Knowledge Base part of the status, without the Context step. Equal to status until the document is indexed.")
    context_status: ContextStatus | None = Field(default=None, description="The AWS Context part: PROCESSING until the Document node is found, then COMPLETED, or FAILED. Null before the document is indexed.")
    error_code: str | None = Field(default=None, description="Machine-readable cause, set only when status is FAILED.")
    error_message: str | None = Field(default=None, description="Readable cause, set only when status is FAILED.")
    context_node_id: str | None = Field(default=None, description="The id of the Document node, once found.")
    entities_extracted: int | None = Field(default=None, description="Entities connected to the Document node, counted from AWS Context once extraction was checked. 0 means AWS Context found none in this document.")
    relationships_extracted: int | None = Field(default=None, description="Relationships of the Document node, counted from AWS Context once extraction was checked.")
