import asyncio
import json
from contextlib import suppress
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from support_engine import streaming
from support_engine.api import create_app
from support_engine.database import Event, Run, RunEvent
from support_engine.messaging import publish_run_notice
from support_engine.repository import save_event
from support_engine.schemas import SupportEvent
from support_engine.simulator import build_event
from support_engine.subscriber import RunNoticeHub, listen_for_run_notices

AUTH = {"Authorization": "Bearer test-stream-token"}


@pytest.fixture
def stream_client(monkeypatch, request):
    sessions = (
        request.getfixturevalue("db_sessions")
        if request.node.get_closest_marker("database")
        else MagicMock()
    )

    async def listen(hub):
        hub.connected()
        await asyncio.Event().wait()

    monkeypatch.setenv("OPERATOR_TOKEN", "test-stream-token")
    monkeypatch.setattr("support_engine.api.listen_for_run_notices", listen)
    with TestClient(create_app(sessions)) as client:
        yield client, sessions


def save_history(sessions, count=2):
    payload = SupportEvent.model_validate(build_event("Private input", "customer_17"))
    with sessions() as session:
        receipt = save_event(session, "stream-test", payload)
    with sessions() as session, session.begin():
        session.get(Run, receipt.run_id).status = "completed"
        rows = [
            RunEvent(
                run_id=receipt.run_id,
                event_type="run.completed" if index == count - 1 else "run.started",
                details={"text": "line one\nline two café"},
            )
            for index in range(count)
        ]
        session.add_all(rows)
        session.flush()
        ids = [row.id for row in rows]
    return receipt.run_id, ids


def parse_events(text):
    return [
        json.loads(line.removeprefix("data: "))
        for line in text.splitlines()
        if line.startswith("data: ")
    ]


@pytest.mark.database
@pytest.mark.parametrize("count", [2, 105])
def test_history_replays_in_order_and_releases_listener(stream_client, count):
    client, sessions = stream_client
    run_id, ids = save_history(sessions, count)
    response = client.get(f"/runs/{run_id}/events", headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    events = parse_events(response.text)
    assert [event["sequence"] for event in events] == ids
    assert [event["run_id"] for event in events] == [str(run_id)] * count
    assert events[-1]["type"] == "run.completed"
    assert events[0]["details"] == {"text": "line one\nline two café"}
    assert f"id: {ids[0]}\nevent: run.started\n" in response.text
    assert "Private input" not in response.text
    assert client.app.state.run_notices.listeners == {}


@pytest.mark.database
def test_last_event_id_resumes_without_duplicate_events(stream_client):
    client, sessions = stream_client
    run_id, ids = save_history(sessions)
    response = client.get(f"/runs/{run_id}/events", headers={**AUTH, "Last-Event-ID": str(ids[0])})
    assert [event["sequence"] for event in parse_events(response.text)] == [ids[1]]
    response = client.get(f"/runs/{run_id}/events", headers={**AUTH, "Last-Event-ID": str(ids[-1])})
    assert response.status_code == 200
    assert parse_events(response.text) == []


@pytest.mark.database
def test_cursor_from_another_run_is_rejected(stream_client):
    client, sessions = stream_client
    first_id, ids = save_history(sessions)
    second_id, _ = save_history(sessions)
    assert first_id != second_id
    response = client.get(
        f"/runs/{second_id}/events", headers={**AUTH, "Last-Event-ID": str(ids[0])}
    )
    assert response.status_code == 400
    assert client.app.state.run_notices.listeners == {}


@pytest.mark.database
def test_unknown_stream_run_returns_404(stream_client):
    client, _ = stream_client
    assert client.get(f"/runs/{uuid4()}/events", headers=AUTH).status_code == 404


@pytest.mark.parametrize("authorization", [None, "Bearer wrong", "Basic credentials"])
def test_stream_requires_operator_authentication(stream_client, authorization):
    client, sessions = stream_client
    headers = {} if authorization is None else {"Authorization": authorization}
    response = client.get(f"/runs/{uuid4()}/events", headers=headers)
    assert response.status_code == 401
    sessions.assert_not_called()


@pytest.mark.parametrize("cursor", ["invalid", "-1", "9223372036854775808"])
def test_invalid_stream_cursor_returns_422(stream_client, cursor):
    client, sessions = stream_client
    response = client.get(f"/runs/{uuid4()}/events", headers={**AUTH, "Last-Event-ID": cursor})
    assert response.status_code == 422
    sessions.assert_not_called()


def test_stream_initial_database_error_returns_503(stream_client):
    client, sessions = stream_client
    sessions.return_value.__enter__.return_value.get.side_effect = SQLAlchemyError("private")
    response = client.get(f"/runs/{uuid4()}/events", headers=AUTH)
    assert response.status_code == 503
    assert "private" not in response.text


def test_stream_reports_unavailable_subscription(stream_client, monkeypatch):
    client, _ = stream_client
    # No database work is needed for this connection failure test.
    monkeypatch.setattr(streaming, "validate_run_cursor", lambda *args: None)
    monkeypatch.setattr(streaming, "SUBSCRIBE_TIMEOUT_SECONDS", 0.01)
    client.portal.call(client.app.state.run_notices.disconnected)
    response = client.get(f"/runs/{uuid4()}/events", headers=AUTH)
    assert response.status_code == 503
    assert client.app.state.run_notices.listeners == {}


def test_heartbeats_do_not_query_or_repeat_progress_and_rotation_releases_listener(monkeypatch):
    async def exercise():
        hub = RunNoticeHub()
        hub.connected()
        subscription = hub.subscribe(uuid4())
        read = MagicMock()
        monkeypatch.setattr(streaming, "read_progress", read)
        monkeypatch.setattr(streaming, "HEARTBEAT_SECONDS", 0.001)
        monkeypatch.setattr(streaming, "MAX_STREAM_SECONDS", 0.01)
        event = {"sequence": 1, "type": "run.started", "details": {}}
        chunks = [
            chunk
            async for chunk in streaming.stream_progress(
                MagicMock(), subscription, 0, ("running", [event])
            )
        ]
        assert sum("data: " in chunk for chunk in chunks) == 1
        assert ": heartbeat\n\n" in chunks
        assert chunks[-1] == ": reconnect for replay\n\n"
        read.assert_not_called()
        assert hub.listeners == {}

    asyncio.run(exercise())


def test_hub_coalesces_notices_routes_by_run_and_invalidates_on_reconnect():
    async def exercise():
        hub = RunNoticeHub()
        hub.connected()
        run_id = uuid4()
        first = hub.subscribe(run_id)
        second = hub.subscribe(run_id)
        unrelated = hub.subscribe(uuid4())
        for _ in range(100):
            hub.notify(run_id)
        assert first.changed.is_set() and second.changed.is_set()
        assert not unrelated.changed.is_set()
        hub.disconnected()
        hub.connected()
        assert not first.healthy and not second.healthy and not unrelated.healthy
        assert unrelated.changed.is_set()
        for listener in (first, second, unrelated):
            listener.close()
        assert hub.listeners == {}

    asyncio.run(exercise())


def test_subscribe_before_replay_and_notice_during_read_is_not_lost(monkeypatch):
    async def exercise():
        hub = RunNoticeHub()
        hub.connected()
        run_id = uuid4()
        queries = []

        def read(sessions, saved_id, after):
            assert hub.listeners[run_id]
            queries.append(after)
            if len(queries) == 1:
                hub.notify(run_id)
                return "running", [{"sequence": 1, "type": "run.started"}]
            if len(queries) == 2:
                # A commit and notice arrive just after this read's empty result.
                hub.notify(run_id)
                return "running", []
            return "completed", [{"sequence": 2, "type": "run.completed"}]

        monkeypatch.setattr(streaming, "validate_run_cursor", lambda *args: None)
        monkeypatch.setattr(streaming, "read_progress", read)
        response = await streaming.run_event_response(MagicMock(), hub, run_id, 0)
        chunks = [chunk async for chunk in response.body_iterator]
        assert [row["sequence"] for row in parse_events("".join(chunks))] == [1, 2]
        assert queries == [0, 1, 1]
        assert hub.listeners == {}

    asyncio.run(exercise())


def test_client_disconnect_releases_listener():
    async def exercise():
        hub = RunNoticeHub()
        hub.connected()
        subscription = hub.subscribe(uuid4())
        response = streaming.RunEventResponse(
            streaming.stream_progress(MagicMock(), subscription, 0, ("running", [])),
            subscription,
        )

        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            pass

        await response({"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send)
        assert hub.listeners == {}

    asyncio.run(exercise())


@pytest.mark.database
@pytest.mark.queue
def test_live_redis_notices_deliver_saved_progress(db_engine, rq_queue, monkeypatch):
    payload = SupportEvent.model_validate(build_event("Private input", "customer_17"))
    with Session(db_engine) as session:
        receipt = save_event(session, "live-stream-" + uuid4().hex, payload)
        event_id = session.get(Run, receipt.run_id).event_id

    async def exercise():
        hub = RunNoticeHub()
        listener = asyncio.create_task(listen_for_run_notices(hub))
        response = None
        pending = None
        try:
            await asyncio.wait_for(hub.ready.wait(), timeout=5)
            response = await streaming.run_event_response(
                sessionmaker(db_engine), hub, receipt.run_id, 0
            )
            stream = response.body_iterator
            assert await anext(stream) == "retry: 1000\n\n"
            pending = asyncio.create_task(anext(stream))
            with Session(db_engine) as session, session.begin():
                session.get(Run, receipt.run_id).status = "running"
                row = RunEvent(run_id=receipt.run_id, event_type="run.started")
                session.add(row)
                session.flush()
                started_id = row.id
            publish_run_notice(str(receipt.run_id))
            chunk = await asyncio.wait_for(pending, timeout=5)
            assert parse_events(chunk)[0]["sequence"] == started_id
            pending = asyncio.create_task(anext(stream))
            publish_run_notice(str(uuid4()))
            done, _ = await asyncio.wait({pending}, timeout=0.02)
            assert not done
            with Session(db_engine) as session, session.begin():
                session.get(Run, receipt.run_id).status = "completed"
                session.add(RunEvent(run_id=receipt.run_id, event_type="run.completed"))
            publish_run_notice(str(receipt.run_id))
            publish_run_notice(str(receipt.run_id))
            chunk = await asyncio.wait_for(pending, timeout=5)
            assert parse_events(chunk)[0]["type"] == "run.completed"
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
            assert hub.listeners == {}
        finally:
            if pending is not None:
                pending.cancel()
                with suppress(asyncio.CancelledError, StopAsyncIteration):
                    await pending
            if response is not None:
                await response.body_iterator.aclose()
            listener.cancel()
            with suppress(asyncio.CancelledError):
                await listener

    try:
        asyncio.run(exercise())
    finally:
        with db_engine.begin() as connection:
            connection.execute(delete(Run).where(Run.id == receipt.run_id))
            connection.execute(delete(Event).where(Event.id == event_id))
