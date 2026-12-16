"""Bedrock Knowledge Base access (read-only).

Knowledge Base ``SW7YW3JPGC`` is a MANAGED knowledge base (verified in Milestone 2), so:

* ``RetrieveAndGenerate`` is NOT used. The SDK documents that it cannot be used with managed
  knowledge bases, and it is not on the read-only allowlist.
* Assistant answers use ``AgenticRetrieveStream`` with the service-managed model
  (``foundationModelType=MANAGED``, so no model ARN), ``generateResponse=True`` and a small
  ``maxAgentIteration``. The final ``result`` event carries the answer, the citations
  (``references[].resultIndex``) and the ``results[]`` they point into.
* Invoice fields are read from ``GetDocumentContent(outputFormat=EXTRACTED)``: the parsed
  document as labelled tables, so no model interprets the numbers.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from botocore.exceptions import BotoCoreError, ClientError

from app.aws.aws_clients import AwsClients
from app.config import Settings
from app.utils.exceptions import AwsServiceUnavailable, translate_aws_error

logger = logging.getLogger("finance_intelligence.bedrock")

# Planner settings for the assistant. Small on purpose: the corpus is a handful of short documents.
ASSISTANT_MAX_RESULTS = 10
ASSISTANT_MAX_AGENT_ITERATIONS = 3

# Limits for downloading the extracted document through the presigned URL AWS returns.
MAX_EXTRACTED_BYTES = 5 * 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 20


@dataclass(frozen=True)
class RawCitation:
    start: int | None
    end: int | None
    result_indexes: list[int]


@dataclass(frozen=True)
class RawResult:
    text: str | None
    metadata: dict[str, Any]


@dataclass(frozen=True)
class AgenticAnswer:
    answer: str | None
    citations: list[RawCitation] = field(default_factory=list)
    results: list[RawResult] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(default_factory=list)  # compact retrieval trace events, in stream order


def _compact_trace(event: dict[str, Any]) -> dict[str, Any]:
    """The readable part of a trace event: step, status, message, the queries it ran, warnings and failures."""
    attributes = event.get("attributes") or {}
    queries: list[str] = []
    for action in attributes.get("actions", []) or []:
        text = ((action.get("retrieve") or {}).get("inputQuery") or {}).get("text")
        if isinstance(text, str):
            queries.append(text)
    warnings: list[str] = []
    for warning in attributes.get("warnings", []) or []:
        message = (warning.get("message") or {}).get("message") or (warning.get("guardrail") or {}).get("message")
        if message:
            warnings.append(message)
    return {
        "id": event.get("id"),
        "step": attributes.get("step"),
        "status": attributes.get("status"),
        "message": attributes.get("message"),
        "queries": queries,
        "result_count": len(attributes.get("retrievalResponse", []) or []),
        "warnings": warnings,
        "failures": [f.get("message") for f in attributes.get("failures", []) or [] if f.get("message")],
    }


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: it could lead away from the amazonaws.com host that was checked."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None  # urllib then raises HTTPError for the 3xx response


_OPENER = urllib.request.build_opener(_RefuseRedirects)


def is_amazonaws_https(url: str) -> bool:
    """True only for an ``https`` URL whose host is ``amazonaws.com`` or one of its subdomains."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()  # the host proper: "user@host" tricks resolve to the real host
    return parsed.scheme == "https" and (host == "amazonaws.com" or host.endswith(".amazonaws.com"))


def download_json(url: str) -> Any:
    """Download and parse a JSON document from a presigned URL returned by AWS.

    The URL is a bearer credential: it is never logged. Only ``https`` URLs on ``*.amazonaws.com``
    are fetched, redirects are refused, the size is capped and there is a timeout.
    """
    if not is_amazonaws_https(url):
        raise AwsServiceUnavailable("AWS returned a download location that is not an HTTPS amazonaws.com URL.")
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with _OPENER.open(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:  # noqa: S310 - scheme and host checked above
            body = response.read(MAX_EXTRACTED_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AwsServiceUnavailable("The extracted document could not be downloaded.") from exc
    if len(body) > MAX_EXTRACTED_BYTES:
        raise AwsServiceUnavailable("The extracted document is larger than the allowed size.")
    try:
        return json.loads(body)
    except ValueError as exc:
        raise AwsServiceUnavailable("The extracted document is not valid JSON.") from exc


class BedrockService:
    def __init__(
        self,
        clients: AwsClients,
        settings: Settings,
        *,
        fetch_json: Callable[[str], Any] = download_json,
    ) -> None:
        self._clients = clients
        self._settings = settings
        self._fetch_json = fetch_json

    # ------------------------------------------------------------------ #
    def ask(self, question: str, history: list[tuple[str, str]] | None = None) -> AgenticAnswer:
        """Run one agentic retrieval over the knowledge base and return the answer with its citations.

        ``history`` is the earlier conversation as ``(user text, assistant text)`` pairs, oldest first, sent in the
        Bedrock message format ``{"role": "user" | "assistant", "content": {"text": ...}}``. Without history the
        request is the same single-question request as before.
        """
        runtime = self._clients.bedrock_agent_runtime
        final: dict[str, Any] | None = None
        trace: list[dict[str, Any]] = []
        messages: list[dict[str, Any]] = []
        for user_text, assistant_text in history or []:
            messages.append({"role": "user", "content": {"text": user_text}})
            messages.append({"role": "assistant", "content": {"text": assistant_text}})
        messages.append({"role": "user", "content": {"text": question}})
        try:
            response = runtime.agentic_retrieve_stream(
                messages=messages,
                retrievers=[
                    {
                        "configuration": {
                            "knowledgeBase": {
                                "knowledgeBaseId": self._settings.bedrock_knowledge_base_id,
                                "retrievalOverrides": {"maxNumberOfResults": ASSISTANT_MAX_RESULTS},
                            }
                        }
                    }
                ],
                agenticRetrieveConfiguration={
                    "foundationModelType": "MANAGED",
                    "rerankingModelType": "MANAGED",
                    "maxAgentIteration": ASSISTANT_MAX_AGENT_ITERATIONS,
                },
                generateResponse=True,
            )
            stream = response["stream"]
            try:
                for event in stream:
                    if "result" in event:
                        final = event["result"]
                    elif "traceEvent" in event:
                        trace.append(_compact_trace(event["traceEvent"]))
            finally:
                close = getattr(stream, "close", None)
                if callable(close):
                    close()
        except (ClientError, BotoCoreError) as exc:  # EventStreamError is a ClientError
            raise translate_aws_error(exc, "AgenticRetrieveStream") from exc

        if final is None:
            raise AwsServiceUnavailable(
                "The retrieval stream ended without a result.", details={"operation": "AgenticRetrieveStream"}
            )
        parsed = self._parse_result(final)
        return AgenticAnswer(answer=parsed.answer, citations=parsed.citations, results=parsed.results, trace=trace)

    @staticmethod
    def _parse_result(result: dict[str, Any]) -> AgenticAnswer:
        generated = result.get("generatedResponse") or {}
        citations = [
            RawCitation(
                start=item.get("startIndex"),
                end=item.get("endIndex"),
                result_indexes=[
                    ref["resultIndex"] for ref in item.get("references", []) if isinstance(ref.get("resultIndex"), int)
                ],
            )
            for item in generated.get("citations", []) or []
        ]
        results = [
            RawResult(text=(item.get("content") or {}).get("text"), metadata=dict(item.get("metadata") or {}))
            for item in result.get("results", []) or []
        ]
        answer = generated.get("answer")
        return AgenticAnswer(answer=answer if isinstance(answer, str) else None, citations=citations, results=results)

    # ------------------------------------------------------------------ #
    def get_extracted_document(self, key: str) -> dict[str, Any]:
        """The knowledge base's parsed version of one document (labelled tables and text blocks)."""
        try:
            response = self._clients.bedrock_agent_runtime.get_document_content(
                knowledgeBaseId=self._settings.bedrock_knowledge_base_id,
                dataSourceId=self._settings.bedrock_data_source_id,
                documentId=f"s3://{self._settings.s3_bucket_name}/{key}",
                outputFormat="EXTRACTED",
            )
        except (ClientError, BotoCoreError) as exc:
            raise translate_aws_error(exc, "GetDocumentContent") from exc
        data = self._fetch_json(response["presignedUrl"])
        if not isinstance(data, dict):
            raise AwsServiceUnavailable("The extracted document has an unexpected format.")
        return data
