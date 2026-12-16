"""SQLite storage for the retrieval comparison.

The application had no database before this feature, so this adds one small SQLite file (standard library, no new
dependency, no server). One connection is opened per operation, which makes the store safe to call from the worker
threads FastAPI and ``asyncio.to_thread`` use.

Tables
------
conversations      one row per conversation
turns              one row per question; ONE turn id is shared by both pipelines
pipeline_results   exactly one row per (turn, pipeline): the answer, timing, status and error of that pipeline alone
result_items       retrieved chunks / nodes / edges / documents, sources and graph elements of one result
citations          citation spans of one result, with their references

The Knowledge Base result and the AWS Context result are separate rows and are never merged or copied into each other.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import BACKEND_DIR
from app.schemas.comparison import (
    PIPELINES,
    CitationReference,
    ComparisonCitation,
    ComparisonTurn,
    Conversation,
    ConversationSummary,
    DocumentReference,
    ContextGraphEdge,
    ContextGraphNode,
    PipelineError,
    PipelineResult,
    RetrievedItem,
)
from app.schemas.document import SourceReference
from app.utils.exceptions import NotFound

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    question TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'complete')),
    created_at TEXT NOT NULL,
    completed_at TEXT,
    UNIQUE (conversation_id, seq)
);
CREATE TABLE IF NOT EXISTS pipeline_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
    pipeline TEXT NOT NULL CHECK (pipeline IN ('knowledge_base', 'aws_context')),
    status TEXT NOT NULL CHECK (status IN ('success', 'error')),
    retrieval_status TEXT NOT NULL,
    answer TEXT,
    message TEXT,
    elapsed_ms INTEGER NOT NULL,
    history_turns_sent INTEGER NOT NULL DEFAULT 0,
    session_id TEXT,
    error_json TEXT,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    trace_json TEXT NOT NULL DEFAULT '[]',
    UNIQUE (turn_id, pipeline)
);
CREATE TABLE IF NOT EXISTS result_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id INTEGER NOT NULL REFERENCES pipeline_results(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('retrieved', 'source', 'graph_node', 'graph_edge', 'document_reference')),
    ordinal INTEGER NOT NULL,
    data_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS citations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id INTEGER NOT NULL REFERENCES pipeline_results(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    span_start INTEGER,
    span_end INTEGER,
    answer_span TEXT,
    references_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_turns_conversation ON turns (conversation_id, seq);
CREATE INDEX IF NOT EXISTS idx_items_result ON result_items (result_id, kind, ordinal);
CREATE INDEX IF NOT EXISTS idx_citations_result ON citations (result_id, ordinal);
"""

TITLE_LENGTH = 80


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id() -> str:
    return uuid.uuid4().hex


def resolve_db_path(configured: str) -> Path:
    path = Path(configured)
    return path if path.is_absolute() else BACKEND_DIR / path


class ComparisonStore:
    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._ready = False

    # ------------------------------------------------------------------ #
    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if not self._ready:
            self._path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self._path, timeout=15)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            if not self._ready:
                connection.executescript(SCHEMA)
                self._ready = True
            with connection:  # one transaction: commit on success, roll back on error
                yield connection

    # ------------------------------------------------------------------ #
    # Conversations and turns
    # ------------------------------------------------------------------ #
    def create_conversation(self, conversation_id: str | None = None, title: str = "New comparison") -> str:
        conversation_id = conversation_id or new_id()
        now = _now()
        with self._connect() as db:
            db.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (conversation_id, title, now, now),
            )
        return conversation_id

    def conversation_exists(self, conversation_id: str) -> bool:
        with self._connect() as db:
            return db.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone() is not None

    def begin_turn(self, conversation_id: str, question: str) -> tuple[str, int]:
        """Save the user's question as the next turn of the conversation. Returns ``(turn_id, seq)``."""
        turn_id = new_id()
        with self._connect() as db:
            if db.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone() is None:
                raise NotFound("Conversation not found.", details={"conversation_id": conversation_id})
            seq = db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM turns WHERE conversation_id = ?", (conversation_id,)).fetchone()[0]
            now = _now()
            db.execute(
                "INSERT INTO turns (id, conversation_id, seq, question, status, created_at) VALUES (?, ?, ?, ?, 'pending', ?)",
                (turn_id, conversation_id, seq, question, now),
            )
            if seq == 1:
                title = " ".join(question.split())
                title = title if len(title) <= TITLE_LENGTH else title[: TITLE_LENGTH - 3].rstrip() + "..."
                db.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id))
            db.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))
        return turn_id, seq

    def complete_turn(self, turn_id: str, results: dict[str, PipelineResult]) -> None:
        """Save both pipeline results of a turn, each in its own row, and mark the turn complete (one transaction)."""
        with self._connect() as db:
            for pipeline in PIPELINES:
                self._insert_result(db, turn_id, results[pipeline])
            now = _now()
            db.execute("UPDATE turns SET status = 'complete', completed_at = ? WHERE id = ?", (now, turn_id))
            db.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = (SELECT conversation_id FROM turns WHERE id = ?)",
                (now, turn_id),
            )

    @staticmethod
    def _insert_result(db: sqlite3.Connection, turn_id: str, result: PipelineResult) -> None:
        cursor = db.execute(
            "INSERT INTO pipeline_results (turn_id, pipeline, status, retrieval_status, answer, message, elapsed_ms, "
            "history_turns_sent, session_id, error_json, warnings_json, trace_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                turn_id,
                result.pipeline,
                result.status,
                result.retrieval_status,
                result.answer,
                result.message,
                result.elapsed_ms,
                result.history_turns_sent,
                result.session_id,
                result.error.model_dump_json() if result.error else None,
                json.dumps(result.warnings),
                json.dumps(result.trace),
            ),
        )
        result_id = cursor.lastrowid
        groups: list[tuple[str, list[Any]]] = [
            ("retrieved", result.retrieved),
            ("source", result.sources),
            ("graph_node", result.graph_nodes),
            ("graph_edge", result.graph_edges),
            ("document_reference", result.document_references),
        ]
        for kind, items in groups:
            for ordinal, item in enumerate(items):
                db.execute(
                    "INSERT INTO result_items (result_id, kind, ordinal, data_json) VALUES (?, ?, ?, ?)",
                    (result_id, kind, ordinal, item.model_dump_json()),
                )
        for ordinal, citation in enumerate(result.citations):
            db.execute(
                "INSERT INTO citations (result_id, ordinal, span_start, span_end, answer_span, references_json) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    result_id,
                    ordinal,
                    citation.span_start,
                    citation.span_end,
                    citation.answer_span,
                    json.dumps([reference.model_dump() for reference in citation.references]),
                ),
            )

    # ------------------------------------------------------------------ #
    # Reading
    # ------------------------------------------------------------------ #
    def list_conversations(self, limit: int = 50) -> list[ConversationSummary]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT c.id, c.title, c.created_at, c.updated_at, "
                "(SELECT COUNT(*) FROM turns t WHERE t.conversation_id = c.id) AS turn_count "
                "FROM conversations c WHERE EXISTS (SELECT 1 FROM turns t WHERE t.conversation_id = c.id) "
                "ORDER BY c.updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            ConversationSummary(
                conversation_id=row["id"], title=row["title"], created_at=row["created_at"],
                updated_at=row["updated_at"], turn_count=row["turn_count"],
            )
            for row in rows
        ]

    def get_conversation(self, conversation_id: str) -> Conversation:
        with self._connect() as db:
            conversation = db.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
            if conversation is None:
                raise NotFound("Conversation not found.", details={"conversation_id": conversation_id})
            turn_rows = db.execute("SELECT * FROM turns WHERE conversation_id = ? ORDER BY seq", (conversation_id,)).fetchall()
            turns = [self._load_turn(db, row) for row in turn_rows]
        return Conversation(
            conversation_id=conversation["id"], title=conversation["title"], created_at=conversation["created_at"],
            updated_at=conversation["updated_at"], turns=turns,
        )

    def get_turn(self, turn_id: str) -> ComparisonTurn:
        with self._connect() as db:
            row = db.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
            if row is None:
                raise NotFound("Turn not found.", details={"turn_id": turn_id})
            return self._load_turn(db, row)

    def _load_turn(self, db: sqlite3.Connection, turn: sqlite3.Row) -> ComparisonTurn:
        results: dict[str, PipelineResult | None] = {p: None for p in PIPELINES}
        for row in db.execute("SELECT * FROM pipeline_results WHERE turn_id = ?", (turn["id"],)).fetchall():
            results[row["pipeline"]] = self._load_result(db, row)
        return ComparisonTurn(
            turn_id=turn["id"],
            conversation_id=turn["conversation_id"],
            seq=turn["seq"],
            question=turn["question"],
            created_at=turn["created_at"],
            knowledge_base=results["knowledge_base"],
            aws_context=results["aws_context"],
        )

    @staticmethod
    def _load_result(db: sqlite3.Connection, row: sqlite3.Row) -> PipelineResult:
        def items(kind: str, model: Any) -> list[Any]:
            data = db.execute(
                "SELECT data_json FROM result_items WHERE result_id = ? AND kind = ? ORDER BY ordinal", (row["id"], kind)
            ).fetchall()
            return [model.model_validate_json(item["data_json"]) for item in data]

        citations = [
            ComparisonCitation(
                answer_span=c["answer_span"],
                span_start=c["span_start"],
                span_end=c["span_end"],
                references=[CitationReference.model_validate(r) for r in json.loads(c["references_json"])],
            )
            for c in db.execute("SELECT * FROM citations WHERE result_id = ? ORDER BY ordinal", (row["id"],)).fetchall()
        ]
        return PipelineResult(
            pipeline=row["pipeline"],
            status=row["status"],
            answer=row["answer"],
            retrieval_status=row["retrieval_status"],
            message=row["message"],
            elapsed_ms=row["elapsed_ms"],
            sources=items("source", SourceReference),
            retrieved=items("retrieved", RetrievedItem),
            citations=citations,
            trace=json.loads(row["trace_json"]),
            graph_nodes=items("graph_node", ContextGraphNode),
            graph_edges=items("graph_edge", ContextGraphEdge),
            document_references=items("document_reference", DocumentReference),
            warnings=json.loads(row["warnings_json"]),
            error=PipelineError.model_validate_json(row["error_json"]) if row["error_json"] else None,
            history_turns_sent=row["history_turns_sent"],
            session_id=row["session_id"],
        )

    def history(self, conversation_id: str, limit: int) -> list[dict[str, Any]]:
        """The last ``limit`` COMPLETE turns, oldest first, as ``{question, answers: {pipeline: answer | None}}``.

        An answer is present only for a pipeline whose own result succeeded with an answer. The two answers are
        read from their own rows and are never mixed.
        """
        with self._connect() as db:
            rows = db.execute(
                "SELECT id, question FROM turns WHERE conversation_id = ? AND status = 'complete' ORDER BY seq DESC LIMIT ?",
                (conversation_id, limit),
            ).fetchall()
            turns: list[dict[str, Any]] = []
            for row in reversed(rows):
                answers: dict[str, str | None] = {p: None for p in PIPELINES}
                for result in db.execute(
                    "SELECT pipeline, status, answer FROM pipeline_results WHERE turn_id = ?", (row["id"],)
                ).fetchall():
                    if result["status"] == "success" and result["answer"] and result["answer"].strip():
                        answers[result["pipeline"]] = result["answer"]
                turns.append({"question": row["question"], "answers": answers})
        return turns
