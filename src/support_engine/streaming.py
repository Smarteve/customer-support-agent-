"""Replay saved progress and stream updates when run notices arrive."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from support_engine.database import Run, RunEvent
from support_engine.subscriber import RunNoticeHub, RunNoticeSubscription

logger = logging.getLogger(__name__)
BATCH_SIZE = 100
HEARTBEAT_SECONDS = 15
MAX_STREAM_SECONDS = 60
SUBSCRIBE_TIMEOUT_SECONDS = 3
TERMINAL_STATUSES = {"completed", "failed", "escalated"}
TERMINAL_EVENTS = {"run.completed", "run.failed", "run.escalated"}


def validate_run_cursor(sessions: sessionmaker, run_id: UUID, after: int) -> None:
    with sessions() as session:
        if session.get(Run, run_id) is None:
            raise HTTPException(status_code=404, detail="Run not found")
        if after:
            cursor_run = session.scalar(select(RunEvent.run_id).where(RunEvent.id == after))
            if cursor_run != run_id:
                raise HTTPException(
                    status_code=400, detail="Last-Event-ID does not belong to this run"
                )


def read_progress(sessions: sessionmaker, run_id: UUID, after: int):
    """Use a short session. Never hold a transaction while waiting for a notice."""
    with sessions() as session:
        run = session.get(Run, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        rows = session.scalars(
            select(RunEvent)
            .where(RunEvent.run_id == run_id, RunEvent.id > after)
            .order_by(RunEvent.id)
            .limit(BATCH_SIZE)
        )
        events = [
            {
                "sequence": row.id,
                "run_id": str(row.run_id),
                "type": row.event_type,
                "created_at": row.created_at.isoformat(),
                "details": row.details,
            }
            for row in rows
        ]
        return run.status, events


def encode_event(event: dict) -> str:
    # JSON escapes line breaks in details, so they cannot split SSE fields.
    data = json.dumps(event, ensure_ascii=False)
    return f"id: {event['sequence']}\nevent: {event['type']}\ndata: {data}\n\n"


class RunEventResponse(StreamingResponse):
    def __init__(self, content, subscription: RunNoticeSubscription):
        super().__init__(
            content,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        self.subscription = subscription

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Also release the listener if the client disconnects before iteration starts.
            self.subscription.close()


async def stream_progress(
    sessions: sessionmaker,
    subscription: RunNoticeSubscription,
    after: int,
    first_page: tuple[str, list[dict]],
) -> AsyncIterator[str]:
    deadline = asyncio.get_running_loop().time() + MAX_STREAM_SECONDS
    status, events = first_page
    try:
        yield "retry: 1000\n\n"
        while subscription.healthy:
            has_more = len(events) == BATCH_SIZE
            for event in events:
                yield encode_event(event)
                after = event["sequence"]
                if event["type"] in TERMINAL_EVENTS:
                    return
            events = []
            if not has_more and status in TERMINAL_STATUSES:
                return
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                # Bound staleness if commit succeeded but publishing the notice failed.
                yield ": reconnect for replay\n\n"
                return
            if not has_more:
                try:
                    await asyncio.wait_for(
                        subscription.changed.wait(), timeout=min(HEARTBEAT_SECONDS, remaining)
                    )
                except TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
            if not subscription.healthy:
                return
            # Clear before reading. A notice during the read remains set for the next pass.
            subscription.changed.clear()
            status, events = await run_in_threadpool(
                read_progress, sessions, subscription.run_id, after
            )
    except (SQLAlchemyError, HTTPException) as exc:
        logger.warning("run_stream_closed category=%s", type(exc).__name__)
        # Headers are already sent. Close so the client can reconnect and replay.
    finally:
        subscription.close()


async def run_event_response(
    sessions: sessionmaker, hub: RunNoticeHub, run_id: UUID, after: int
) -> RunEventResponse:
    # Verify existence and cursor even if Redis is unavailable. This is not history replay.
    # The actual history read starts only after both Redis and the local listener are ready.
    try:
        await run_in_threadpool(validate_run_cursor, sessions, run_id, after)
    except SQLAlchemyError as exc:
        logger.warning("run_stream_read_failed category=%s", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="Run storage unavailable. Retry later."
        ) from exc
    try:
        await asyncio.wait_for(hub.ready.wait(), timeout=SUBSCRIBE_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=503, detail="Progress subscription unavailable. Retry later."
        ) from exc
    subscription = hub.subscribe(run_id)
    try:
        first_page = await run_in_threadpool(read_progress, sessions, run_id, after)
        if not subscription.healthy:
            raise HTTPException(
                status_code=503, detail="Progress subscription unavailable. Retry later."
            )
        return RunEventResponse(
            stream_progress(sessions, subscription, after, first_page), subscription
        )
    except SQLAlchemyError as exc:
        subscription.close()
        logger.warning("run_stream_read_failed category=%s", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="Run storage unavailable. Retry later."
        ) from exc
    except BaseException:
        subscription.close()
        raise
