"""Runs one question through the Knowledge Base and AWS Context at the same time and stores both results.

Per question:
1. validate the question and find (or create) the conversation;
2. load the saved conversation and build ONE history per pipeline: the earlier questions with that pipeline's OWN
   answers (the Knowledge Base answer never goes into the AWS Context history, and the other way round);
3. save the question, then run both retrievals concurrently, each in its own worker thread with its own timeout;
4. save both results (one row each, one shared turn id) and return the stored turn.

A failure or timeout in one pipeline is turned into that pipeline's error result. It does not touch the other one.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, AsyncIterator, Callable

from app.schemas.comparison import (
    PIPELINES,
    ComparisonTurn,
    Conversation,
    ConversationList,
    Pipeline,
    PipelineResult,
)
from app.services.comparison_store import ComparisonStore
from app.services.retrieval_common import Retrieval, error_result
from app.utils.exceptions import AppError, NotFound, UpstreamTimeout
from app.utils.validators import validate_question

logger = logging.getLogger("finance_intelligence.comparison")

# The same limits apply to both pipelines.
MAX_HISTORY_TURNS = 10
MAX_HISTORY_ANSWER_CHARS = 6000
# Each pipeline gets this long. It is above the AWS read timeouts, so an AWS timeout normally reports first.
PIPELINE_TIMEOUT_SECONDS = 140.0


def history_for(pipeline: Pipeline, prior_turns: list[dict]) -> tuple[list[tuple[str, str]], int]:
    """The ``(question, answer)`` pairs to send to ``pipeline``, and how many earlier turns had to be left out.

    Only this pipeline's own answers are used. A turn this pipeline could not answer is left out as a whole (question
    and answer), because both APIs expect alternating user/assistant messages.
    """
    pairs: list[tuple[str, str]] = []
    omitted = 0
    for turn in prior_turns:
        answer = turn["answers"].get(pipeline)
        if not answer:
            omitted += 1
            continue
        if len(answer) > MAX_HISTORY_ANSWER_CHARS:
            answer = answer[: MAX_HISTORY_ANSWER_CHARS - 3].rstrip() + "..."
        pairs.append((turn["question"], answer))
    return pairs, omitted


class ComparisonService:
    def __init__(
        self,
        store: ComparisonStore,
        knowledge_base: Retrieval,
        aws_context: Retrieval,
        *,
        timeout_seconds: float = PIPELINE_TIMEOUT_SECONDS,
    ) -> None:
        self._store = store
        self._retrievals: dict[Pipeline, Retrieval] = {"knowledge_base": knowledge_base, "aws_context": aws_context}
        self._timeout = timeout_seconds
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task[None]] = set()  # keeps running turns alive when the client has gone

    # ------------------------------------------------------------------ #
    async def compare(self, question: str, conversation_id: str | None = None) -> ComparisonTurn:
        """Run the question through both pipelines and return the stored turn when both have finished."""
        question, conversation_id = await self._prepare(question, conversation_id)
        return await self._execute(question, conversation_id, None)

    async def compare_stream(self, question: str, conversation_id: str | None = None) -> AsyncIterator[dict[str, Any]]:
        """Like ``compare`` but yields events as they happen, so each panel can show its result as soon as it is ready.

        Events (JSON-ready dicts): ``turn`` (the question is saved), one ``result`` per pipeline in the order they
        finish, then ``complete`` with the stored turn, or ``error`` if the turn could not be saved. A bad question or
        an unknown conversation raises here, before the first event, so the caller can answer with a normal HTTP error.

        The work runs in its own task: if the client disconnects, both results are still collected and saved.
        """
        question, conversation_id = await self._prepare(question, conversation_id)
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def produce() -> None:
            try:
                await self._execute(question, conversation_id, queue.put_nowait)
            except Exception as exc:  # noqa: BLE001 - reported to the client as an event
                logger.exception("Comparison turn failed")
                message = exc.message if isinstance(exc, AppError) else "The comparison could not be saved. See the backend log."
                queue.put_nowait({"event": "error", "error": {"code": getattr(exc, "code", "internal_error"), "message": message}})
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(produce())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

        async def events() -> AsyncIterator[dict[str, Any]]:
            while (event := await queue.get()) is not None:
                yield event

        return events()

    async def _prepare(self, question: str, conversation_id: str | None) -> tuple[str, str]:
        question = validate_question(question)
        if conversation_id is None:
            conversation_id = await asyncio.to_thread(self._store.create_conversation)
        elif not await asyncio.to_thread(self._store.conversation_exists, conversation_id):
            raise NotFound("Conversation not found.", details={"conversation_id": conversation_id})
        return question, conversation_id

    async def _execute(self, question: str, conversation_id: str, emit: Callable[[dict[str, Any]], None] | None) -> ComparisonTurn:
        def send(event: dict[str, Any]) -> None:
            if emit is not None:
                emit(event)

        # One turn at a time per conversation, so the history a turn sees is complete and the turn numbers stay in order.
        lock = self._locks.setdefault(conversation_id, asyncio.Lock())
        async with lock:
            prior = await asyncio.to_thread(self._store.history, conversation_id, MAX_HISTORY_TURNS)
            histories = {p: history_for(p, prior) for p in PIPELINES}
            turn_id, seq = await asyncio.to_thread(self._store.begin_turn, conversation_id, question)
            send({"event": "turn", "turn_id": turn_id, "conversation_id": conversation_id, "seq": seq, "question": question})

            async def run_one(pipeline: Pipeline) -> tuple[Pipeline, PipelineResult]:
                result = await self._run(pipeline, question, histories[pipeline][0], conversation_id)
                omitted = histories[pipeline][1]
                if omitted:
                    result.warnings.append(
                        f"{omitted} earlier question(s) were not sent as history because this pipeline had no answer for them."
                    )
                send({"event": "result", "pipeline": pipeline, "result": result.model_dump(mode="json")})
                return pipeline, result

            # Both pipelines start together; each result is announced the moment it is ready.
            finished = dict(await asyncio.gather(*(run_one(p) for p in PIPELINES)))
            await asyncio.to_thread(self._store.complete_turn, turn_id, finished)
        turn = await asyncio.to_thread(self._store.get_turn, turn_id)
        send({"event": "complete", "turn": turn.model_dump(mode="json")})
        return turn

    async def _run(self, pipeline: Pipeline, question: str, history: list[tuple[str, str]], conversation_id: str) -> PipelineResult:
        started = time.perf_counter()
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._retrievals[pipeline].retrieve, question, history, conversation_id),
                timeout=self._timeout,
            )
        except asyncio.TimeoutError:
            elapsed = round((time.perf_counter() - started) * 1000)
            return error_result(
                pipeline,
                UpstreamTimeout(
                    f"No answer arrived within {int(self._timeout)} seconds.", details={"pipeline": pipeline}
                ),
                elapsed,
                history_turns_sent=len(history),
            )
        except Exception as exc:  # noqa: BLE001 - a retrieval module should not raise; if it does, only this pipeline fails
            elapsed = round((time.perf_counter() - started) * 1000)
            return error_result(pipeline, exc, elapsed, history_turns_sent=len(history))

    # ------------------------------------------------------------------ #
    def list_conversations(self) -> ConversationList:
        return ConversationList(conversations=self._store.list_conversations())

    def get_conversation(self, conversation_id: str) -> Conversation:
        return self._store.get_conversation(conversation_id)
